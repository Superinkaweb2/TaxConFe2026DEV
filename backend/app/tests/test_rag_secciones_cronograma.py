"""Descubrimiento de secciones, cronograma vigente y enlaces sin LLM."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.config import settings
from app.rag import discover
from app.rag.cronograma import (
    es_consulta_cronograma_directa,
    parsear_tabla_html,
    parsear_vencimientos,
    periodo_esperado,
    responder_cronograma,
    url_cronograma_anual,
)
from app.rag.discover import (
    Seccion,
    buscar_secciones,
    descubrir_secciones,
    extraer_enlaces,
    limpiar_cache_secciones,
    obtener_secciones,
    secciones_semilla,
)
from app.rag.retrieve import Recuperacion
from app.rag.web import (
    _resultado_enlace_encontrado,
    es_solicitud_enlace,
    recuperar_web,
    resolver_enlace,
)

TEXTO_MENSUAL_NOV_2026 = (
    "1|2026|11|\n"
    "2|17|12|\n"
    "2|18|12|\n"
    "2|21|12|\n"
    "2|22|12|\n"
    "2|23|12|\n"
    "2|24|12|\n"
    "3|28|12|\n"
)
TEXTO_ATRASO_NOV_2026 = (
    "1|2026|11|\n"
    "2|16|12|\n"
    "2|17|12|\n"
    "2|18|12|\n"
    "2|21|12|\n"
    "2|22|12|\n"
    "2|23|12|\n"
    "3|24|12|\n"
)


# --- Descubrimiento de secciones -----------------------------------------


def test_extraer_enlaces_descarta_dominios_ajenos_y_anclas() -> None:
    html = """
    <nav>
      <a href="/institucional/quienessomos/index.html">Información institucional</a>
      <a href="https://www.sunat.gob.pe/orientacion/plazo.html#seccion">Plazo</a>
      <a href="https://evil.example/fuera">Fuera</a>
      <a href="https://sunat.gob.pe.evil.example/tambien">Fuera 2</a>
      <a href="javascript:void(0)">Botón</a>
      <a href="mailto:alguien@sunat.gob.pe">Correo</a>
      <a href="/imagenes/logo.png">Logo</a>
    </nav>
    """
    enlaces = extraer_enlaces(
        html, "https://www.sunat.gob.pe/", dominios=("sunat.gob.pe", "gob.pe")
    )
    textos = {texto: url for texto, url in enlaces}
    assert (
        textos["Información institucional"]
        == "https://www.sunat.gob.pe/institucional/quienessomos/index.html"
    )
    assert textos["Plazo"] == "https://www.sunat.gob.pe/orientacion/plazo.html"
    assert "Fuera" not in textos
    assert "Fuera 2" not in textos
    assert "Botón" not in textos
    assert "Correo" not in textos
    assert "Logo" not in textos
    assert all("evil.example" not in url for _texto, url in enlaces)
    assert all("#" not in url for _texto, url in enlaces)


@pytest.mark.asyncio
async def test_descubrir_secciones_lee_menu_y_descarta_dominio_ajeno(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def robots_permite(_url: str) -> bool:
        return True

    monkeypatch.setattr(discover, "_robots_permite", robots_permite)
    home = """
    <html><body>
      <nav>
        <a href="/institucional/quienessomos/index.html">Información institucional</a>
        <a href="https://www.sunat.gob.pe/institucional/contactenos/presencial_csc_servicios.html#canales">
          Canales de atención
        </a>
        <a href="https://evil.example/falso">Sección externa</a>
        <a href="/imagenes/logo.png">Logo</a>
      </nav>
    </body></html>
    """
    pedidas: list[str] = []

    async def fetch(url: str) -> str | None:
        pedidas.append(url)
        if url == "https://www.sunat.gob.pe/":
            return home
        return "<html><body><nav></nav></body></html>"

    secciones = await descubrir_secciones(
        ("sunat.gob.pe",), max_paginas=1, max_profundidad=1, fetch=fetch
    )
    por_titulo = {seccion.titulo: seccion.url for seccion in secciones}
    assert (
        por_titulo["Información institucional"]
        == "https://www.sunat.gob.pe/institucional/quienessomos/index.html"
    )
    assert (
        por_titulo["Canales de atención"]
        == "https://www.sunat.gob.pe/institucional/contactenos/presencial_csc_servicios.html"
    )
    assert "Sección externa" not in por_titulo
    assert all("evil.example" not in seccion.url for seccion in secciones)
    assert all("#" not in seccion.url for seccion in secciones)
    assert pedidas == ["https://www.sunat.gob.pe/"]


def test_buscar_secciones_por_similitud_sin_llm() -> None:
    mejor = buscar_secciones(
        "información institucional de SUNAT", secciones_semilla(), maximo=1
    )
    assert mejor
    assert mejor[0][1].titulo == "Información institucional"
    assert (
        mejor[0][1].url
        == "https://www.sunat.gob.pe/institucional/quienessomos/index.html"
    )
    assert buscar_secciones("consulta general", secciones_semilla(), maximo=1) == []


@pytest.mark.asyncio
async def test_indice_secciones_se_cachea(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limpiar_cache_secciones()

    async def robots_permite(_url: str) -> bool:
        return True

    monkeypatch.setattr(discover, "_robots_permite", robots_permite)
    llamadas = 0

    async def fetch(_url: str) -> str | None:
        nonlocal llamadas
        llamadas += 1
        return "<html><body><nav></nav></body></html>"

    try:
        primera = await obtener_secciones(fetch=fetch)
        despues_primera = llamadas
        segunda = await obtener_secciones(fetch=fetch)
        assert primera == segunda
        assert llamadas == despues_primera
    finally:
        limpiar_cache_secciones()


# --- Cronograma determinista ---------------------------------------------


def test_parsear_vencimientos_txt_sunat() -> None:
    tabla = parsear_vencimientos(
        TEXTO_MENSUAL_NOV_2026,
        tipo="mensual",
        url="https://www.sunat.gob.pe/",
        fecha_fuente=date(2026, 12, 14),
    )
    assert tabla.periodo == date(2026, 11, 1)
    assert [v.fecha for v in tabla.vencimientos] == [
        date(2026, 12, 17),
        date(2026, 12, 18),
        date(2026, 12, 21),
        date(2026, 12, 22),
        date(2026, 12, 23),
        date(2026, 12, 24),
        date(2026, 12, 28),
    ]
    assert tabla.vencimientos[3].etiqueta == "4 y 5"
    assert tabla.vencimientos[6].digitos is None


def test_parsear_vencimientos_rueda_el_anio_si_cruza_diciembre() -> None:
    tabla = parsear_vencimientos(
        "1|2026|12|\n" + "\n".join("2|15|01|\n" for _ in range(7)),
        tipo="mensual",
        url="https://www.sunat.gob.pe/",
        fecha_fuente=date(2027, 1, 5),
    )
    assert tabla.periodo == date(2026, 12, 1)
    assert all(v.fecha == date(2027, 1, 15) for v in tabla.vencimientos)


def test_parsear_tabla_html_de_cronograma() -> None:
    html = """
    <html><body>
      <table>
        <tr>
          <th>Período</th><th>0</th><th>1</th><th>2 y 3</th>
          <th>4 y 5</th><th>6 y 7</th><th>8 y 9</th>
          <th>Buenos contribuyentes y UESP</th>
        </tr>
        <tr>
          <td>Nov-2026</td><td>17 Dic</td><td>18 Dic</td><td>21 Dic</td>
          <td>22 Dic</td><td>23 Dic</td><td>24 Dic</td><td>28 Dic</td>
        </tr>
      </table>
    </body></html>
    """
    tabla = parsear_tabla_html(
        html,
        tipo="mensual",
        url="https://www.sunat.gob.pe/orientacion/cronogramas/2026/cObligacionMensual2026.html",
        fecha_fuente=date(2026, 12, 14),
        periodo_preferido=date(2026, 11, 1),
    )
    assert tabla is not None
    assert tabla.periodo == date(2026, 11, 1)
    assert tabla.vencimientos[0].fecha == date(2026, 12, 17)
    assert tabla.vencimientos[3].digitos == (4, 5)
    assert tabla.vencimientos[3].fecha == date(2026, 12, 22)
    assert tabla.vencimientos[-1].fecha == date(2026, 12, 28)


def test_periodo_esperado_este_mes_es_mes_anterior() -> None:
    assert periodo_esperado(
        "cronograma de vencimientos de este mes para RUC 0", date(2026, 12, 14)
    ) == date(2026, 11, 1)
    assert periodo_esperado(
        "cronograma de vencimientos de este mes para RUC 0", date(2027, 1, 15)
    ) == date(2026, 12, 1)
    assert periodo_esperado(
        "cronograma de octubre de 2026 para RUC 0", date(2026, 12, 14)
    ) == date(2026, 10, 1)


def test_consulta_cronograma_directa_excluye_renta_anual() -> None:
    assert es_consulta_cronograma_directa(
        "cronograma de vencimientos de este mes para RUC terminado en 0, 5 y 9"
    )
    assert not es_consulta_cronograma_directa(
        "¿Cuál es el cronograma de renta anual 2026?"
    )
    assert not es_consulta_cronograma_directa("¿Qué es el cronograma de obligaciones?")


@pytest.mark.asyncio
async def test_responder_cronograma_este_mes_diciembre_2026() -> None:
    async def fetch_mensual(_url: str) -> str:
        return TEXTO_MENSUAL_NOV_2026

    resultado = await responder_cronograma(
        "cronograma de vencimientos de este mes para RUC terminado en 0, 5 y 9",
        date(2026, 12, 14),
        fecha_fuente=date(2026, 12, 14),
        fetch_texto=fetch_mensual,
    )
    assert resultado.abstencion is False
    assert resultado.motivo_abstencion is None
    assert resultado.url == "https://www.sunat.gob.pe/"
    texto = resultado.respuesta
    assert "Período tributario de la tabla: noviembre de 2026." in texto
    assert "consultado el 14 de diciembre de 2026" in texto
    assert "RUC terminado en 0: 17 de diciembre de 2026" in texto
    assert "RUC terminado en 4 o 5" in texto
    assert "22 de diciembre de 2026" in texto
    assert "RUC terminado en 8 o 9" in texto
    assert "24 de diciembre de 2026" in texto
    assert "corresponde al período tributario de noviembre de 2026" in texto


@pytest.mark.asyncio
async def test_responder_cronograma_elige_tabla_de_atraso() -> None:
    urls: list[str] = []

    async def fetch_por_url(url: str) -> str:
        urls.append(url)
        if url.endswith("vencimientosRegistrosElectronicos.txt"):
            return TEXTO_ATRASO_NOV_2026
        return TEXTO_MENSUAL_NOV_2026

    resultado = await responder_cronograma(
        "cronograma de atraso de registros electrónicos de este mes para RUC terminado en 0, 8 y 9",
        date(2026, 12, 14),
        fecha_fuente=date(2026, 12, 14),
        fetch_texto=fetch_por_url,
    )
    assert urls and urls[-1].endswith("vencimientosRegistrosElectronicos.txt")
    assert resultado.abstencion is False
    assert "Cronograma de atraso de registros electrónicos" in resultado.respuesta
    assert "RUC terminado en 0: 16 de diciembre de 2026" in resultado.respuesta
    assert "RUC terminado en 8 o 9" in resultado.respuesta
    assert "23 de diciembre de 2026" in resultado.respuesta
    assert "24 de diciembre de 2026" not in resultado.respuesta


@pytest.mark.asyncio
async def test_enero_2027_no_usa_url_2026_ni_fechas_de_otro_periodo() -> None:
    fecha = date(2027, 1, 15)
    url_2027 = url_cronograma_anual(fecha)
    assert url_2027 == (
        "https://www.sunat.gob.pe/orientacion/cronogramas/"
        "2027/cObligacionMensual2027.html"
    )
    assert "2026" not in url_2027

    async def fuente_noviembre_2026(_url: str) -> str:
        return TEXTO_MENSUAL_NOV_2026

    resultado = await responder_cronograma(
        "cronograma de vencimientos de este mes para RUC terminado en 0, 5 y 9",
        fecha,
        fecha_fuente=fecha,
        fetch_texto=fuente_noviembre_2026,
    )
    assert resultado.abstencion is True
    assert resultado.motivo_abstencion == "PERIODO_NO_COINCIDE"
    assert "noviembre de 2026" in resultado.respuesta
    assert "diciembre de 2026" in resultado.respuesta
    assert "17 de diciembre de 2026" not in resultado.respuesta
    assert "22 de diciembre de 2026" not in resultado.respuesta

    async def sin_texto(_url: str) -> None:
        return None

    async def sin_html(_url: str) -> None:
        return None

    paginas_vistas: list[date] = []

    async def paginas(referencia: date) -> list[str]:
        paginas_vistas.append(referencia)
        return [url_cronograma_anual(referencia)]

    sin_fuente = await responder_cronograma(
        "cronograma de vencimientos de este mes para RUC terminado en 0",
        fecha,
        fecha_fuente=fecha,
        fetch_texto=sin_texto,
        fetch_html=sin_html,
        paginas=paginas,
    )
    assert paginas_vistas == [fecha]
    assert sin_fuente.abstencion is True
    assert sin_fuente.motivo_abstencion == "CRONOGRAMA_NO_DISPONIBLE"
    assert "2027" in sin_fuente.url
    assert "2026" not in sin_fuente.url
    assert "17 de diciembre de 2026" not in sin_fuente.respuesta
    assert "No inventaré fechas" in sin_fuente.respuesta


# --- Enlaces oficiales sin LLM -------------------------------------------


@pytest.mark.parametrize(
    ("pregunta", "url_esperada"),
    [
        (
            "enlace de contacto de SUNAT",
            "https://www.sunat.gob.pe/institucional/contactenos/presencial_csc_servicios.html",
        ),
        (
            "información institucional de SUNAT",
            "https://www.sunat.gob.pe/institucional/quienessomos/index.html",
        ),
        (
            "libro de reclamaciones SUNAT",
            "https://www.sunat.gob.pe/institucional/contactenos/libroReclamaciones/comoPresentar-reclamo-queja-sugerencia.html",
        ),
        (
            "una sección del sitio de gob.pe sobre clave SOL",
            "https://www.gob.pe/393-obtener-clave-sol",
        ),
    ],
)
@pytest.mark.asyncio
async def test_resolver_enlace_usa_atajo_real_sin_red(
    pregunta: str,
    url_esperada: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_red(*_args, **_kwargs):
        raise AssertionError("No debe consultar la red si hay coincidencia clara")

    monkeypatch.setattr("app.rag.web.obtener_secciones", no_red)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", no_red)
    monkeypatch.setattr("app.rag.web._resultados_bing", no_red)

    assert es_solicitud_enlace(pregunta) is not None
    resultado = await resolver_enlace(pregunta)
    assert resultado.encontrado is True
    assert resultado.url == url_esperada
    assert resultado.url is not None and "#" not in resultado.url
    assert "Fuente web · no verificada" in resultado.respuesta


def test_enlace_descarta_ancla_y_dominio_ajeno() -> None:
    con_ancla = _resultado_enlace_encontrado(
        "https://www.sunat.gob.pe/institucional/contactenos/presencial_csc_servicios.html#mapa",
        "Contacto",
    )
    assert con_ancla.encontrado is True
    assert con_ancla.url == (
        "https://www.sunat.gob.pe/institucional/contactenos/presencial_csc_servicios.html"
    )
    assert "#" not in (con_ancla.url or "")

    ajeno = _resultado_enlace_encontrado("https://evil.example/contacto", "Contacto")
    assert ajeno.encontrado is False
    assert ajeno.url is None


def test_pregunta_con_explicacion_no_se_toma_como_enlace() -> None:
    assert es_solicitud_enlace("enlace de contacto de SUNAT") is not None
    assert es_solicitud_enlace("¿Qué es el libro de reclamaciones?") is None
    assert es_solicitud_enlace("¿Cuál es el plazo para presentar la declaración?") is None
    assert es_solicitud_enlace("cronograma de vencimientos de este mes para RUC 0") is None


@pytest.mark.asyncio
async def test_resolver_enlace_desconocido_no_inventa_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def sin_secciones():
        return ()

    async def sin_resultados(*_args, **_kwargs):
        return []

    monkeypatch.setattr("app.rag.web.obtener_secciones", sin_secciones)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", sin_resultados)
    monkeypatch.setattr("app.rag.web._resultados_bing", sin_resultados)

    resultado = await resolver_enlace("dame el enlace de la sección zzz inventada")
    assert resultado.encontrado is False
    assert resultado.url is None
    assert "No encontré ese enlace" in resultado.respuesta
    assert "No inventaré una URL" in resultado.respuesta
    assert "Secciones más parecidas" in resultado.respuesta


# --- Portal de SUNAT: atajo con typos y palabras de más ----------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pregunta",
    [
        "dame el link de sunat, rapido",
        "damee el link de sunat!",
        "link sunat porfa",
        "send me sunat link asap",
        "me da o link da sunat rapido",
        "linkk de sunnat",
    ],
)
async def test_solicitud_de_sunat_devuelve_el_portal(
    pregunta: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_red(*_args, **_kwargs):
        raise AssertionError("El portal sembrado no debe consultar la red")

    monkeypatch.setattr("app.rag.web.obtener_secciones", no_red)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", no_red)
    monkeypatch.setattr("app.rag.web._resultados_bing", no_red)

    assert es_solicitud_enlace(pregunta) is not None
    resultado = await resolver_enlace(pregunta)
    assert resultado.encontrado is True
    assert resultado.url == "https://www.sunat.gob.pe"


@pytest.mark.asyncio
async def test_otra_seccion_no_se_confunde_con_el_portal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_red(*_args, **_kwargs):
        raise AssertionError("La semilla de clave SOL no debe consultar la red")

    monkeypatch.setattr("app.rag.web.obtener_secciones", no_red)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", no_red)
    monkeypatch.setattr("app.rag.web._resultados_bing", no_red)

    resultado = await resolver_enlace("dame el link de clave sol de sunat")
    assert resultado.encontrado is True
    assert resultado.url == "https://www.gob.pe/393-obtener-clave-sol"


@pytest.mark.asyncio
async def test_enlace_puro_sin_coincidencia_no_usa_rag_ni_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
    from app.rag.service import ProveedoresRAG, responder

    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    async def sin_secciones():
        return ()

    async def sin_resultados(*_args, **_kwargs):
        return []

    async def no_corpus(*_args, **_kwargs):
        raise AssertionError("Una solicitud pura de enlace no debe consultar el corpus")

    monkeypatch.setattr("app.rag.web.obtener_secciones", sin_secciones)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", sin_resultados)
    monkeypatch.setattr("app.rag.web._resultados_bing", sin_resultados)
    monkeypatch.setattr("app.rag.service.recuperar", no_corpus)

    llm = FakeLLMProvider()
    embeddings = FakeEmbeddingProvider()
    resultado = await responder(
        "dame el link de la sección zzz inventada",
        date(2026, 12, 14),
        ProveedoresRAG(llm, embeddings),
        engine=object(),  # type: ignore[arg-type]
    )
    assert llm.call_count == 0
    assert embeddings.llamadas == []
    assert resultado["modo"] == "enlace"
    assert resultado["abstencion"] is True
    assert resultado["motivo_abstencion"] == "ENLACE_NO_ENCONTRADO"
    assert "No encontré ese enlace" in resultado["respuesta"]
    assert "Secciones más parecidas" in resultado["respuesta"]


@pytest.mark.asyncio
async def test_responder_enlace_claro_no_llama_al_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
    from app.rag.service import ProveedoresRAG, responder

    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    async def no_red(*_args, **_kwargs):
        raise AssertionError("La coincidencia clara no debe consultar la red")

    monkeypatch.setattr("app.rag.web.obtener_secciones", no_red)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", no_red)
    monkeypatch.setattr("app.rag.web._resultados_bing", no_red)

    llm = FakeLLMProvider()
    embeddings = FakeEmbeddingProvider()
    resultado = await responder(
        "enlace de contacto de SUNAT",
        date(2026, 12, 14),
        ProveedoresRAG(llm, embeddings),
        engine=object(),  # type: ignore[arg-type]
    )
    assert llm.call_count == 0
    assert embeddings.llamadas == []
    assert resultado["modo"] == "enlace"
    assert resultado["abstencion"] is False
    assert resultado["motivo_abstencion"] is None
    assert resultado["citas"][0]["origen"] == "web"
    assert resultado["citas"][0]["etiqueta_fuente"] == "Fuente web · no verificada"
    assert resultado["citas"][0]["url_oficial"] == (
        "https://www.sunat.gob.pe/institucional/contactenos/presencial_csc_servicios.html"
    )
    assert resultado["fragmentos_usados"] == []


@pytest.mark.asyncio
async def test_responder_enlace_no_encontrado_se_abstiene_sin_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
    from app.rag.service import ProveedoresRAG, responder

    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    async def sin_corpus(*_args, **_kwargs):
        return Recuperacion([])

    async def sin_secciones():
        return ()

    async def sin_resultados(*_args, **_kwargs):
        return []

    async def sin_web(*_args, **_kwargs):
        return Recuperacion([])

    monkeypatch.setattr("app.rag.service.recuperar", sin_corpus)
    monkeypatch.setattr("app.rag.service._recuperar_web_si_habilitada", sin_web)
    monkeypatch.setattr("app.rag.web.obtener_secciones", sin_secciones)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", sin_resultados)
    monkeypatch.setattr("app.rag.web._resultados_bing", sin_resultados)

    llm = FakeLLMProvider()
    resultado = await responder(
        "dame el enlace de la sección zzz inventada",
        date(2026, 12, 14),
        ProveedoresRAG(llm, FakeEmbeddingProvider()),
        engine=object(),  # type: ignore[arg-type]
    )
    assert llm.call_count == 0
    assert resultado["modo"] == "enlace"
    assert resultado["abstencion"] is True
    assert resultado["motivo_abstencion"] == "ENLACE_NO_ENCONTRADO"
    assert resultado["citas"] == []


@pytest.mark.asyncio
async def test_responder_cronograma_directo_no_llama_al_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
    from app.rag.service import ProveedoresRAG, responder

    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    async def fetch_mensual(_url: str) -> str:
        return TEXTO_MENSUAL_NOV_2026

    monkeypatch.setattr("app.rag.cronograma._fetch_texto", fetch_mensual)

    llm = FakeLLMProvider()
    embeddings = FakeEmbeddingProvider()
    resultado = await responder(
        "cronograma de vencimientos de este mes para RUC terminado en 0, 5 y 9",
        date(2026, 12, 14),
        ProveedoresRAG(llm, embeddings),
        engine=object(),  # type: ignore[arg-type]
    )
    assert llm.call_count == 0
    assert embeddings.llamadas == []
    assert resultado["modo"] == "cronograma"
    assert resultado["abstencion"] is False
    assert "RUC terminado en 0: 17 de diciembre de 2026" in resultado["respuesta"]
    assert resultado["citas"][0]["url_oficial"] == "https://www.sunat.gob.pe/"
    assert resultado["citas"][0]["etiqueta_fuente"] == "Fuente web · no verificada"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pregunta",
    [
        "enlace de contacto de SUNAT",
        "cronograma de vencimientos de este mes para RUC terminado en 0, 5 y 9",
    ],
)
async def test_respuesta_directa_no_crea_proveedores_ni_embeddings(
    pregunta: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag.service import responder

    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    async def fetch_mensual(_url: str) -> str:
        return TEXTO_MENSUAL_NOV_2026

    async def no_crear_proveedor():
        raise AssertionError(
            "La respuesta directa no debe crear el LLM ni el proveedor de embeddings"
        )

    monkeypatch.setattr("app.rag.cronograma._fetch_texto", fetch_mensual)
    monkeypatch.setattr("app.rag.service.crear_llm_provider", no_crear_proveedor)
    monkeypatch.setattr(
        "app.rag.service.crear_embedding_provider", no_crear_proveedor
    )

    resultado = await responder(pregunta, date(2026, 12, 14))

    assert resultado["modo"] in {"enlace", "cronograma"}
    assert resultado["abstencion"] is False
