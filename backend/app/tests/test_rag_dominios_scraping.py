"""Scoping por dominio: SBS, CDN de gob.pe y descubrimiento por secciones.

El filtro de validez es el dominio permitido: toda sección dentro de
``sbs.gob.pe`` o ``cdn.www.gob.pe`` es una fuente válida. Estos tests no
llaman a la red ni al LLM.
"""

from __future__ import annotations

import asyncio
import time

import pytest

import app.rag.web as web
from app.rag.discover import (
    DOMINIOS_SIN_PORTADA,
    Seccion,
    _entradas,
    buscar_secciones,
    limpiar_cache_secciones,
    obtener_secciones,
    puntuar_seccion,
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


# --- Emparejamiento por tema (título + ruta) --------------------------------


def test_encuentra_la_seccion_por_el_tema_de_la_ruta() -> None:
    # El menú de SBS dice «Promedio»; el tema está en la ruta.
    seccion = Seccion(
        titulo="Promedio",
        url="https://www.sbs.gob.pe/estadisticas/tasa-de-interes/tasas-de-interes-promedio",
    )
    assert puntuar_seccion("tasas de interés SBS depósitos y créditos", seccion) >= 2.5
    assert (
        buscar_secciones(
            "tasas de interés SBS depósitos y créditos", [seccion], maximo=1
        )
        != []
    )


def test_reconoce_el_plural_del_tema() -> None:
    seccion = Seccion(
        titulo="Promedio",
        url="https://www.sbs.gob.pe/estadisticas/tasa-de-interes/tasas-de-interes-promedio",
    )
    # «tasas» (consulta) y «tasa» (ruta) son el mismo tema.
    assert puntuar_seccion("tasa de interes", seccion) >= 2.5


def test_las_palabras_de_mas_no_penalizan_ni_por_idioma() -> None:
    seccion = Seccion(
        titulo="Índices y tasas",
        url="https://www.sunat.gob.pe/indicestasas/index.html",
        alias=("tasas", "uit", "tim"),
    )
    # La descripción de la sección («tasas») queda cubierta por la consulta:
    # las palabras sobrantes no restan, aunque estén en otro idioma.
    assert puntuar_seccion("tasas de interés del sistema financiero", seccion) >= 2.5
    assert puntuar_seccion("tasas of the financial system please", seccion) >= 2.5
    # Una consulta de una sola palabra: sí coincide con su tema.
    assert puntuar_seccion("tasas", seccion) >= 2.5
    # Una consulta que no toca la descripción no coincide.
    assert puntuar_seccion("poda imaginaria de ficha verde", seccion) == 0.0


def test_tolera_errores_de_escritura_y_palabras_pegadas() -> None:
    seccion = Seccion(
        titulo="Obtener clave SOL",
        url="https://www.gob.pe/393-obtener-clave-sol",
        alias=("clave sol", "clave", "sol"),
    )
    assert puntuar_seccion("link de clavesol", seccion) >= 2.5
    assert puntuar_seccion("link de clave sol", seccion) >= 2.5


# --- Rastreo en paralelo y en segundo plano ---------------------------------


def test_el_rastreo_descarga_varias_paginas_en_paralelo() -> None:
    from app.rag import discover

    async def robots_permite(_url: str) -> bool:
        return True

    original_robots = discover._robots_permite
    discover._robots_permite = robots_permite  # type: ignore[assignment]
    concurrentes = 0
    maximo_concurrentes = 0

    async def fetch(_url: str) -> str | None:
        nonlocal concurrentes, maximo_concurrentes
        concurrentes += 1
        maximo_concurrentes = max(maximo_concurrentes, concurrentes)
        await asyncio.sleep(0.05)
        concurrentes -= 1
        return "<html><body><nav></nav></body></html>"

    try:
        asyncio.run(
            discover.descubrir_secciones(
                ("sunat.gob.pe", "sbs.gob.pe", "gob.pe", "mef.gob.pe"),
                max_paginas=4,
                max_profundidad=0,
                fetch=fetch,
            )
        )
    finally:
        discover._robots_permite = original_robots  # type: ignore[assignment]

    assert maximo_concurrentes > 1


def test_el_rastreo_continua_si_el_llamador_se_cansa_de_esperar() -> None:
    """Si el llamador agota su tiempo, el índice se cachea igual."""
    from app.rag import discover

    async def robots_permite(_url: str) -> bool:
        return True

    original_robots = discover._robots_permite
    discover._robots_permite = robots_permite  # type: ignore[assignment]
    llamadas = 0

    async def fetch(_url: str) -> str | None:
        nonlocal llamadas
        llamadas += 1
        await asyncio.sleep(0.2)
        return "<html><body><nav></nav></body></html>"

    async def escenario() -> None:
        limpiar_cache_secciones()
        try:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(
                    obtener_secciones(fetch=fetch), timeout=0.05
                )
            # El rastreo sigue en segundo plano: se espera a que termine.
            for _ in range(50):
                await asyncio.sleep(0.05)
                if llamadas and discover._CACHE_SECCIONES:
                    break
            assert discover._CACHE_SECCIONES, "el índice debió quedar cacheado"
        finally:
            limpiar_cache_secciones()

    try:
        asyncio.run(escenario())
    finally:
        discover._robots_permite = original_robots  # type: ignore[assignment]


def test_el_rastreo_respeta_el_tiempo_maximo() -> None:
    from app.rag import discover

    async def robots_permite(_url: str) -> bool:
        return True

    original_robots = discover._robots_permite
    discover._robots_permite = robots_permite  # type: ignore[assignment]

    async def fetch(_url: str) -> str | None:
        await asyncio.sleep(0.2)
        return "<html><body><nav></nav></body></html>"

    inicio = time.monotonic()
    try:
        asyncio.run(
            discover.descubrir_secciones(
                ("sunat.gob.pe", "sbs.gob.pe", "gob.pe", "mef.gob.pe"),
                max_paginas=10,
                max_profundidad=1,
                fetch=fetch,
                tiempo_maximo=0.1,
            )
        )
    finally:
        discover._robots_permite = original_robots  # type: ignore[assignment]

    assert time.monotonic() - inicio < 2.0
