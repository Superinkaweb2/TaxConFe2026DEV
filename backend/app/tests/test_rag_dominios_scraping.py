"""Scoping por dominio: SBS, CDN de gob.pe y descubrimiento por secciones.

El filtro de validez es el dominio permitido: toda sección dentro de
``sbs.gob.pe`` o ``cdn.www.gob.pe`` es una fuente válida. Estos tests no
llaman a la red ni al LLM.
"""

from __future__ import annotations

import asyncio

import app.rag.web as web
from app.rag.discover import (
    DOMINIOS_SIN_PORTADA,
    Seccion,
    _entradas,
)
from app.rag.web import (
    _dominios_mencionados,
    _dominios_permitidos,
    _prioridad_dominio,
    _resultados_secciones,
    _url_permitida,
)

URL_CDN_DEVOLUCION = (
    "https://cdn.www.gob.pe/uploads/document/file/11091632/"
    "8910047-pasos-para-consultar-la-solicitud-de-devolucion.pdf"
)
URL_CDN_PDA = (
    "https://cdn.www.gob.pe/uploads/document/file/1428957/"
    "1327886-pda-guia-de-los-archivos-oficiales-de-la-sunat.pdf?v=1795106498"
)
URL_CDN_SUBSIDIO = (
    "https://cdn.www.gob.pe/uploads/document/file/10989696/8842993-subsidio-extraordinario.pdf"
)


# --- Dominios permitidos -----------------------------------------------------


def test_sbs_y_cdn_gob_pe_son_dominios_permitidos() -> None:
    dominios = _dominios_permitidos()
    assert "sbs.gob.pe" in dominios
    assert "cdn.www.gob.pe" in dominios


def test_cualquier_seccion_del_dominio_permitido_es_valida() -> None:
    # El filtro es el dominio: una ruta interna desconocida también vale.
    assert _url_permitida("https://www.sbs.gob.pe/que-hacemos/tasas/")
    assert _url_permitida("https://sbs.gob.pe/institucional/leyes/")
    assert _url_permitida(URL_CDN_DEVOLUCION)
    assert _url_permitida(URL_CDN_PDA)
    assert _url_permitida(URL_CDN_SUBSIDIO)
    # Un host ajeno sigue fuera, aunque el archivo sea un PDF.
    assert not _url_permitida("https://ejemplo.com/documento.pdf")
    assert not _url_permitida("https://cdn.gob.pe.ajeno.net/documento.pdf")


# --- Descubrimiento de secciones --------------------------------------------


def test_cada_dominio_tiene_portada_para_descubrir_sus_secciones() -> None:
    entradas = _entradas(("sunat.gob.pe", "sbs.gob.pe", "gob.pe", "mef.gob.pe"))
    assert "https://www.sbs.gob.pe/" in entradas
    assert "https://www.sunat.gob.pe/" in entradas
    assert "https://www.gob.pe/sunat" in entradas


def test_el_cdn_de_gob_pe_no_se_rastrea_como_portada() -> None:
    # El CDN es un almacén de archivos: sus documentos se descubren por los
    # enlaces publicados en las páginas oficiales, no rastreando el almacén.
    assert "cdn.www.gob.pe" in DOMINIOS_SIN_PORTADA
    entradas = _entradas(("sbs.gob.pe", "cdn.www.gob.pe"))
    assert "https://www.sbs.gob.pe/" in entradas
    assert not any("cdn.www.gob.pe" in entrada for entrada in entradas)


# --- Prioridad por dominio mencionado ---------------------------------------


def test_detecta_el_dominio_mencionado_en_la_consulta() -> None:
    assert "sbs.gob.pe" in _dominios_mencionados("¿Qué tasas publica la SBS?")
    assert "sunat.gob.pe" in _dominios_mencionados("Tipos de cambio de SUNAT")
    assert _dominios_mencionados("consulta general sobre invoices") == set()


def test_prioriza_el_dominio_que_menciona_la_consulta() -> None:
    mencionados = _dominios_mencionados("¿Qué tasas publica la SBS?")
    assert _prioridad_dominio("https://www.sbs.gob.pe/tasas/", mencionados) < 0
    assert _prioridad_dominio("https://www.sunat.gob.pe/tasas/", mencionados) == 0


def test_las_secciones_del_dominio_mencionado_van_primero() -> None:
    secciones = (
        Seccion(titulo="SBS tasas de interés", url="https://www.sunat.gob.pe/tasas/"),
        Seccion(titulo="SBS tasas de interés", url="https://www.sbs.gob.pe/tasas/"),
    )

    async def obtener_falso() -> tuple[Seccion, ...]:
        return secciones

    original = web.obtener_secciones
    web.obtener_secciones = obtener_falso  # type: ignore[assignment]
    try:
        resultados = asyncio.run(
            _resultados_secciones("¿Qué tasas de interés publica la SBS?", 5)
        )
    finally:
        web.obtener_secciones = original  # type: ignore[assignment]

    assert resultados[0][0] == "https://www.sbs.gob.pe/tasas/"
    assert resultados[1][0] == "https://www.sunat.gob.pe/tasas/"
