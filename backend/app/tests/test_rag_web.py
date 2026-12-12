"""Retrieval web opcional, efímero y seguro; no escribe verificación."""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import date
from uuid import UUID

import httpx
import pytest

from app.core.config import settings
from app.rag.retrieve import Fragmento, Recuperacion
from app.rag.validate import normalizar
from app.rag.web import (
    USER_AGENT,
    _decodificar_enlace_bing,
    _dominio_permitido,
    _descargar_completo,
    _extraer_enlaces_html,
    _fragmentos_pagina,
    _fuentes_directas,
    _puntuar,
    _resultados_bing,
    _resultados_busqueda,
    _resultados_gobpe,
    _url_permitida,
    recuperar_web,
)


def _fragmento_prueba(**cambios) -> Fragmento:
    datos = dict(
        id=1,
        fragmento_id="F1",
        fuente_id=UUID("00000000-0000-4000-8000-000000000001"),
        nivel=2,
        tipo="informe_sunat",
        titulo="Fuente de prueba",
        numero=None,
        sigla=None,
        referencia=None,
        texto="Texto oficial de prueba con evidencia suficiente para citar.",
        url_oficial="https://www.sunat.gob.pe/",
        es_prueba=False,
        tema=None,
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=1.0,
        similitud=None,
        coincidencia_lexica=True,
    )
    datos.update(cambios)
    return Fragmento(**datos)


def test_dominios_y_urls_restringidos() -> None:
    dominios = ["sunat.gob.pe", "gob.pe", "mef.gob.pe"]
    assert _dominio_permitido("www.sunat.gob.pe", dominios)
    assert _dominio_permitido("orientacion.sunat.gob.pe", dominios)
    assert _dominio_permitido("mef.gob.pe", dominios)
    assert not _dominio_permitido("sunat.gob.pe.evil.example", dominios)
    assert not _dominio_permitido("evil.example", dominios)

    assert _url_permitida("https://www.sunat.gob.pe/orientacion/plazo.html")
    assert not _url_permitida("http://www.sunat.gob.pe/orientacion/plazo.html")
    assert not _url_permitida("https://localhost/secret")
    assert not _url_permitida("https://127.0.0.1/secret")
    assert not _url_permitida("https://169.254.169.254/latest/meta-data")
    assert not _url_permitida("https://user:pass@www.sunat.gob.pe/a")
    assert not _url_permitida("https://www.sunat.gob.pe:444/a")
    assert not _url_permitida("https://example.com/a")

    # Cabeceras HTTP exigen ASCII; el error 'charmap'/UnicodeEncodeError no debe volver.
    USER_AGENT.encode("ascii")


def test_scoring_encuentra_ruc_4_y_5_noviembre_22_dic() -> None:
    pregunta = "¿Qué día tengo que declarar en noviembre si mi RUC termina en 4?"
    fragmento = """
    CRONOGRAMA DE OBLIGACIONES MENSUALES - EJERCICIO 2026
    PERÍODO TRIBUTARIO FECHA DE VENCIMIENTO SEGÚN EL ÚLTIMO DÍGITO DEL RUC
    0 1 2 y 3 4 y 5 6 y 7 8 y 9
    Nov-2026
    17 Dic 18 Dic 21 Dic 22 Dic 23 Dic 24 Dic 28 Dic
    """
    assert _puntuar(pregunta, fragmento) > _puntuar(pregunta, "Página sin relación")
    assert "4 y 5" in normalizar(fragmento)
    assert "nov-2026" in normalizar(fragmento)
    assert "22 dic" in normalizar(fragmento)


def test_sbs_dominio_permitido_y_fuente_directa() -> None:
    assert _url_permitida("https://www.sbs.gob.pe/home")
    assert _url_permitida("https://sbs.gob.pe")
    assert not _url_permitida("https://sbs.gob.pe.evil.example")
    assert _url_permitida("https://www.sbs.gob.pe/Portals/0/documento.pdf")
    fuentes = _fuentes_directas("Consulta sobre SBS", date(2026, 12, 10))
    assert (
        "https://www.gob.pe/sbs",
        "Superintendencia de Banca, Seguros y AFP - SBS",
    ) in fuentes


@pytest.mark.asyncio
async def test_redireccion_http_inseguro_se_convierte_a_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peticiones: list[str] = []
    inicial = "https://www.sbs.gob.pe/home"

    class ClienteFalso:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url: str) -> httpx.Response:
            peticiones.append(url)
            request = httpx.Request("GET", url)
            if len(peticiones) == 1:
                return httpx.Response(
                    301,
                    headers={"location": "http://www.sbs.gob.pe/"},
                    request=request,
                )
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                content=(
                    b"<!DOCTYPE html><html><body><p>"
                    b"Contenido oficial accesible de la SBS."
                    b"</p></body></html>"
                ),
                request=request,
            )

    async def dns_publico(_host: str) -> bool:
        return True

    monkeypatch.setattr("app.rag.web.httpx.AsyncClient", lambda *_args, **_kwargs: ClienteFalso())
    monkeypatch.setattr("app.rag.web._dns_publico", dns_publico)

    await _descargar_completo(inicial, "SBS")

    assert peticiones == [inicial, "https://www.sbs.gob.pe/"]
    assert not any(url.lower().startswith("http://") for url in peticiones)


def test_extraer_enlaces_html_internos_y_permitidos() -> None:
    html = """
    <a href="/empresas/ruc-4">RUC 4</a>
    <a href="https://www.sunat.gob.pe/orientacion/plazo.html#seccion">Plazo</a>
    <a href="https://example.com/fuera">Fuera</a>
    <a href="javascript:void(0)">Botón JS</a>
    <a href="mailto:x@example.com">Mail</a>
    <a href="/imagenes/logo.png">Logo</a>
    <a href="/documentos/ayuda.pdf">PDF</a>
    """
    enlaces = _extraer_enlaces_html(html, "https://www.sunat.gob.pe/empresas")
    assert "https://www.sunat.gob.pe/empresas/ruc-4" in enlaces
    assert "https://www.sunat.gob.pe/orientacion/plazo.html" in enlaces
    assert "https://www.sunat.gob.pe/documentos/ayuda.pdf" in enlaces
    assert not any("example.com" in enlace for enlace in enlaces)
    assert not any("javascript" in enlace or "mailto" in enlace for enlace in enlaces)
    assert not any(enlace.endswith(".png") for enlace in enlaces)


def test_fragmentos_web_conservan_fuente_y_no_marcan_verificado() -> None:
    url = "https://www.sunat.gob.pe/orientacion/cronogramas/2026/cObligacionMensual2026.html"
    texto = "Nov-2026\n17 Dic\n18 Dic\n21 Dic\n22 Dic\n" + ("RUC 4 y 5\n" * 20)
    fragmentos = _fragmentos_pagina(
        url=url,
        titulo="SUNAT - Cronograma",
        texto=texto,
        pregunta="RUC termina en 4",
        inicio_id=1,
    )
    assert fragmentos
    assert fragmentos[0].url_oficial == url
    assert fragmentos[0].titulo == "SUNAT - Cronograma"
    assert fragmentos[0].nivel == 2
    assert fragmentos[0].es_prueba is False
    assert fragmentos[0].vigente_desde is None
    assert fragmentos[0].vigente_hasta is None
    assert not hasattr(fragmentos[0], "verificado")


@pytest.mark.asyncio
async def test_recuperar_web_sin_flag_no_consulta_web(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_retrieval_enabled", False)

    async def no_llamar(*_args, **_kwargs):
        raise AssertionError("No debe buscar web con flag apagado")

    monkeypatch.setattr("app.rag.web._urls_candidatas", no_llamar)
    resultado = await recuperar_web("SUNAT", date(2026, 12, 10))
    assert resultado.fragmentos == []
    assert resultado.motivo_abstencion == "SIN_FRAGMENTOS"


@pytest.mark.asyncio
async def test_recuperar_web_real_mock_cita_y_schedule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_retrieval_enabled", True)
    url = "https://www.sunat.gob.pe/orientacion/cronogramas/2026/cObligacionMensual2026.html"
    contenido = """
    CRONOGRAMA DE OBLIGACIONES MENSUALES - EJERCICIO 2026
    PERÍODO TRIBUTARIO FECHA DE VENCIMIENTO SEGÚN EL ÚLTIMO DÍGITO DEL RUC
    0 1 2 y 3 4 y 5 6 y 7 8 y 9
    Nov-2026
    17 Dic 18 Dic 21 Dic 22 Dic 23 Dic 24 Dic 28 Dic
    Base Legal: Resolución de Superintendencia N° 281-2022/SUNAT.
    Nota: cada casilla indica el último dígito del RUC y día calendario.
    Sólo los dígitos 0 y 1 tienen un día por separado; los demás se agrupan 4 y 5.
    """

    async def fake_urls(_pregunta, _fecha, _maximo):
        return [(url, "SUNAT - Cronograma")]

    async def fake_download(_url, _titulo):
        return contenido, [], _url

    monkeypatch.setattr("app.rag.web._urls_candidatas", fake_urls)
    monkeypatch.setattr("app.rag.web._descargar_completo", fake_download)

    recuperacion = await recuperar_web(
        "¿Qué día tengo que declarar en noviembre si mi RUC termina en 4?",
        date(2026, 12, 10),
    )
    assert recuperacion.motivo_abstencion is None
    assert recuperacion.fragmentos
    todo = "\n".join(fragmento.texto for fragmento in recuperacion.fragmentos)
    assert "Nov-2026" in todo
    assert "4 y 5" in todo
    assert "22 Dic" in todo or "22\nDic" in todo


@pytest.mark.asyncio
async def test_responder_combina_corpus_y_web_aunque_local_tenga_evidencia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
    from app.rag.service import ProveedoresRAG, responder

    local = Fragmento(
        id=1,
        fragmento_id="F1",
        fuente_id=UUID("00000000-0000-4000-8000-000000000001"),
        nivel=2,
        tipo="informe_sunat",
        titulo="Corpus - RUC",
        numero=None,
        sigla=None,
        referencia="Registro",
        texto="El RUC identifica al contribuyente ante la administración tributaria.",
        url_oficial="https://www.sunat.gob.pe/",
        es_prueba=False,
        tema=None,
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=1.0,
        similitud=None,
        coincidencia_lexica=True,
    )
    web = replace(
        local,
        id=2,
        fuente_id=UUID("00000000-0000-4000-8000-000000000002"),
        titulo="gob.pe - Inscripción en el RUC",
        texto="La inscripción en el RUC se realiza por Sunat Virtual o App Personas.",
        url_oficial="https://www.gob.pe/284-inscripcion-en-el-ruc",
        origen="web",
    )
    local_iniciado = asyncio.Event()
    web_iniciado = asyncio.Event()

    async def local_con_evidencia(*_args, **_kwargs):
        local_iniciado.set()
        await asyncio.wait_for(web_iniciado.wait(), timeout=1)
        return Recuperacion([local])

    llamadas_web = 0

    async def web_con_evidencia(*_args, **_kwargs):
        nonlocal llamadas_web
        llamadas_web += 1
        web_iniciado.set()
        await asyncio.wait_for(local_iniciado.wait(), timeout=1)
        return Recuperacion([web])

    monkeypatch.setattr("app.rag.service.recuperar", local_con_evidencia)
    monkeypatch.setattr("app.rag.service.recuperar_web", web_con_evidencia)
    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    llm = FakeLLMProvider(
        [
            {
                "respuesta": "Respuesta con ambas fuentes [F1][F2].",
                "citas": [
                    {"fragmento_id": "F1", "cita_textual": local.texto},
                    {"fragmento_id": "F2", "cita_textual": web.texto},
                ],
                "conflicto": False,
                "sin_evidencia": False,
            }
        ]
    )
    resultado = await responder(
        "RUC e inscripción",
        date(2026, 12, 10),
        ProveedoresRAG(llm, FakeEmbeddingProvider()),
        engine=object(),  # type: ignore[arg-type]
    )
    assert llamadas_web == 1
    assert llm.call_count == 1
    assert resultado["modo"] == "redactado"
    assert [cita["origen"] for cita in resultado["citas"]] == ["corpus", "web"]
    cita_web = resultado["citas"][1]
    assert cita_web["url_oficial"] == web.url_oficial
    assert cita_web["etiqueta_fuente"] == "Fuente web · no verificada"
    assert "verificado" not in cita_web


@pytest.mark.asyncio
async def test_responder_usa_web_desde_la_primera_generacion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
    from app.rag.service import ProveedoresRAG, responder

    local = Fragmento(
        id=1,
        fragmento_id="F1",
        fuente_id=UUID("00000000-0000-4000-8000-000000000001"),
        nivel=2,
        tipo="informe_sunat",
        titulo="SUNAT - RUC",
        numero=None,
        sigla=None,
        referencia=None,
        texto="El RUC identifica a la persona natural ante SUNAT.",
        url_oficial="https://www.sunat.gob.pe/",
        es_prueba=False,
        tema=None,
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=1.0,
        similitud=None,
        coincidencia_lexica=True,
    )
    web = Fragmento(
        id=2,
        fragmento_id="F1",
        fuente_id=UUID("00000000-0000-4000-8000-000000000002"),
        nivel=2,
        tipo="informe_sunat",
        titulo="SUNAT - Cronograma",
        numero=None,
        sigla=None,
        referencia="Dic-2026",
        texto="Cronograma 2026: RUC 4 y 5 vence el 22 Dic.",
        url_oficial=(
            "https://www.sunat.gob.pe/orientacion/cronogramas/"
            "2026/cObligacionMensual2026.html"
        ),
        es_prueba=False,
        tema=None,
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=1.0,
        similitud=None,
        coincidencia_lexica=True,
        origen="web",
    )

    async def local_con_fragmentos(*_args, **_kwargs):
        return Recuperacion([local])

    llamadas_web = 0

    async def web_con_fragmentos(*_args, **_kwargs):
        nonlocal llamadas_web
        llamadas_web += 1
        return Recuperacion([web])

    monkeypatch.setattr("app.rag.service.recuperar", local_con_fragmentos)
    monkeypatch.setattr("app.rag.service.recuperar_web", web_con_fragmentos)
    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    llm = FakeLLMProvider(
        [
            {
                "respuesta": "Según el cronograma, vence el 22 Dic [F1].",
                "citas": [{"fragmento_id": "F1", "cita_textual": web.texto}],
                "conflicto": False,
                "sin_evidencia": False,
            },
        ]
    )
    resultado = await responder(
        "¿Qué día vence la declaración de una persona natural según su RUC?",
        date(2026, 12, 10),
        ProveedoresRAG(llm, FakeEmbeddingProvider()),
        engine=object(),  # type: ignore[arg-type]
    )
    assert llamadas_web == 1
    assert resultado["abstencion"] is False
    assert resultado["modo"] == "redactado"
    assert resultado["citas"][0]["url_oficial"] == web.url_oficial
    assert resultado["citas"][0]["origen"] == "web"


@pytest.mark.asyncio
async def test_responder_mantiene_abstencion_si_la_web_tampoco_ayuda(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
    from app.rag.service import ProveedoresRAG, responder

    local = Fragmento(
        id=1,
        fragmento_id="F1",
        fuente_id=UUID("00000000-0000-4000-8000-000000000001"),
        nivel=2,
        tipo="informe_sunat",
        titulo="SUNAT - RUC",
        numero=None,
        sigla=None,
        referencia=None,
        texto="El RUC identifica a la persona natural ante SUNAT.",
        url_oficial="https://www.sunat.gob.pe/",
        es_prueba=False,
        tema=None,
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=1.0,
        similitud=None,
        coincidencia_lexica=True,
    )

    async def local_con_fragmentos(*_args, **_kwargs):
        return Recuperacion([local])

    llamadas_web = 0

    async def web_sin_fragmentos(*_args, **_kwargs):
        nonlocal llamadas_web
        llamadas_web += 1
        return Recuperacion([], motivo_abstencion="SIN_FRAGMENTOS")

    monkeypatch.setattr("app.rag.service.recuperar", local_con_fragmentos)
    monkeypatch.setattr("app.rag.service.recuperar_web", web_sin_fragmentos)
    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    llm = FakeLLMProvider(
        [
            {
                "respuesta": "La evidencia local no alcanza.",
                "citas": [],
                "conflicto": False,
                "sin_evidencia": True,
            }
        ]
    )
    resultado = await responder(
        "¿Qué día declara una persona natural según su RUC?",
        date(2026, 12, 10),
        ProveedoresRAG(llm, FakeEmbeddingProvider()),
        engine=object(),  # type: ignore[arg-type]
    )
    assert llamadas_web == 1
    assert resultado["abstencion"] is True
    assert resultado["motivo_abstencion"] == "EVIDENCIA_BAJA"


@pytest.mark.asyncio
async def test_recursive_crawl_acotado_dentro_de_sitios_permitidos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_retrieval_enabled", True)
    inicial = "https://www.sunat.gob.pe/empresas"
    relacionada = "https://www.sunat.gob.pe/empresas/ruc-4"
    bloqueada = "https://example.com/fuera"

    async def fake_urls(_pregunta, _fecha, _maximo):
        return [(inicial, "Empresas SUNAT")]

    async def fake_download(url, _titulo):
        if url == inicial:
            return "Empresas SUNAT", [relacionada, bloqueada], url
        if url == relacionada:
            return "RUC terminado en 4 información relacionada con vencimientos", [], url
        raise AssertionError(f"No debe descargar dominio bloqueado: {url}")

    monkeypatch.setattr("app.rag.web._urls_candidatas", fake_urls)
    monkeypatch.setattr("app.rag.web._descargar_completo", fake_download)

    recuperacion = await recuperar_web("RUC termina en 4", date(2026, 12, 10), maximo_paginas=4)
    urls = {fragmento.url_oficial for fragmento in recuperacion.fragmentos}
    assert relacionada in urls
    assert bloqueada not in urls
    assert len(recuperacion.fragmentos) <= 8


class _RespuestaFalsa:
    def __init__(self, *, texto: str = "", datos: dict | None = None) -> None:
        self.text = texto
        self._datos = datos
        self.status_code = 200
        self.headers = {"content-type": "text/html; charset=utf-8"}

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        assert self._datos is not None
        return self._datos


class _ClienteFalso:
    def __init__(self, respuesta: _RespuestaFalsa, llamadas: list) -> None:
        self._respuesta = respuesta
        self.llamadas = llamadas

    async def __aenter__(self) -> "_ClienteFalso":
        return self

    async def __aexit__(self, *_args) -> bool:
        return False

    async def get(self, url: str, **kwargs) -> _RespuestaFalsa:
        self.llamadas.append((url, kwargs))
        return self._respuesta


def _enlace_bing(destino: str) -> str:
    codificado = base64.urlsafe_b64encode(destino.encode()).decode().rstrip("=")
    return f"https://www.bing.com/ck/a?!&&p=abc&u=a1{codificado}&ntb=1"


def test_decodifica_enlaces_de_bing() -> None:
    destino = "https://www.sunat.gob.pe/orientacion/ruc"
    assert _decodificar_enlace_bing(_enlace_bing(destino)) == destino
    assert _decodificar_enlace_bing(destino) == destino


@pytest.mark.asyncio
async def test_resultados_bing_filtran_dominios_oficiales(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html = f"""
    <ol>
      <li class="b_algo">
        <h2><a href="{_enlace_bing('https://www.sunat.gob.pe/orientacion/ruc')}">
        SUNAT &amp; RUC</a></h2>
        <p>ficha</p>
      </li>
      <li class="b_algo">
        <h2><a href="https://example.com/no-oficial">No oficial</a></h2>
      </li>
    </ol>
    """
    respuesta = _RespuestaFalsa(texto=html)
    llamadas: list = []
    monkeypatch.setattr(
        "app.rag.web.httpx.AsyncClient",
        lambda *args, **kwargs: _ClienteFalso(respuesta, llamadas),
    )

    encontrados = await _resultados_bing("RUC", 5)
    assert encontrados == [
        ("https://www.sunat.gob.pe/orientacion/ruc", "SUNAT & RUC")
    ]
    assert llamadas
    consulta = llamadas[0][1]["params"]["q"]
    assert "site:sunat.gob.pe" in consulta


@pytest.mark.asyncio
async def test_resultados_gobpe_parsean_json_oficial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    datos = {
        "data": {
            "attributes": {
                "results": [
                    {
                        "url": (
                            "<a href=\"https://www.gob.pe/institucion/sunat/"
                            "informes-publicaciones/123\">Ver</a>"
                        ),
                        "name_with_parent": "SUNAT - Cronograma 2026",
                    },
                    {
                        "url": "<a href=\"https://evil.example/falso\">Ver</a>",
                        "name_with_parent": "Falso",
                    },
                ]
            }
        }
    }
    respuesta = _RespuestaFalsa(datos=datos)
    llamadas: list = []
    monkeypatch.setattr(
        "app.rag.web.httpx.AsyncClient",
        lambda *args, **kwargs: _ClienteFalso(respuesta, llamadas),
    )

    encontrados = await _resultados_gobpe("cronograma", 5)
    assert encontrados == [
        (
            "https://www.gob.pe/institucion/sunat/informes-publicaciones/123",
            "SUNAT - Cronograma 2026",
        )
    ]
    assert llamadas[0][0] == "https://www.gob.pe/busquedas.json"


@pytest.mark.asyncio
async def test_busqueda_auto_usa_gobpe_antes_de_bing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_search_provider", "auto")
    monkeypatch.setattr(settings, "web_search_api_key", "")

    async def bing(_pregunta: str, _maximo: int):
        raise AssertionError("Bing no debe llamarse si gob.pe ya encontró fuentes")

    async def gobpe(_pregunta: str, _maximo: int):
        return [
            ("https://www.sunat.gob.pe/a", "SUNAT A"),
            ("https://www.gob.pe/b", "gob.pe B"),
            ("https://example.com/fuera", "Fuera"),
        ]

    monkeypatch.setattr("app.rag.web._resultados_bing", bing)
    monkeypatch.setattr("app.rag.web._resultados_gobpe", gobpe)

    encontrados = await _resultados_busqueda("cronograma", 5)
    assert encontrados == [
        ("https://www.sunat.gob.pe/a", "SUNAT A"),
        ("https://www.gob.pe/b", "gob.pe B"),
    ]


@pytest.mark.asyncio
async def test_busqueda_auto_deja_bing_como_ultimo_respaldo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_search_provider", "bing")
    monkeypatch.setattr(settings, "web_search_api_key", "")
    llamadas: list[str] = []

    async def gobpe(_pregunta: str, _maximo: int):
        llamadas.append("gobpe")
        return []

    async def bing(_pregunta: str, _maximo: int):
        llamadas.append("bing")
        return [("https://www.sunat.gob.pe/a", "SUNAT A")]

    monkeypatch.setattr("app.rag.web._resultados_gobpe", gobpe)
    monkeypatch.setattr("app.rag.web._resultados_bing", bing)

    assert await _resultados_busqueda("RUC", 5) == [
        ("https://www.sunat.gob.pe/a", "SUNAT A")
    ]
    assert llamadas == ["gobpe", "bing"]


def test_temporal_filtra_cronogramas_antiguos_y_prioriza_web() -> None:
    from app.rag.prompts import construir_prompt
    from app.rag.service import _combinar_recuperaciones

    viejo = _fragmento_prueba(
        titulo="Cronograma Renta Anual 2024",
        texto="Cronograma Renta Anual 2024: fechas de vencimiento de mayo de 2025.",
    )
    norma = _fragmento_prueba(
        id=2,
        fuente_id=UUID("00000000-0000-4000-8000-000000000003"),
        titulo="Norma general sobre declaración anual",
        texto="La declaración jurada anual se presenta dentro del plazo fijado por SUNAT.",
    )
    web = _fragmento_prueba(
        id=3,
        fuente_id=UUID("00000000-0000-4000-8000-000000000002"),
        titulo="SUNAT - Período vigente",
        texto="La fuente web vigente contiene el período consultado y sus fechas oficiales.",
        url_oficial="https://www.sunat.gob.pe/orientacion/vigente.html",
        origen="web",
    )

    recuperacion, temporal = _combinar_recuperaciones(
        Recuperacion([viejo, norma]),
        Recuperacion([web]),
        "¿Cuál es el plazo para presentar la declaración jurada anual de renta?",
        date(2026, 12, 12),
    )

    assert temporal is True
    assert recuperacion.fragmentos == [
        replace(web, fragmento_id="F1"),
        replace(norma, fragmento_id="F2"),
    ]
    _system, usuario = construir_prompt(
        "¿Cuál es el plazo?",
        recuperacion.fragmentos,
        False,
        fecha_referencia=date(2026, 12, 12),
        temporal=temporal,
    )
    assert "FECHA_DE_HOY: 2026-12-12" in usuario
    assert "Da prioridad a los fragmentos con origen=web" in usuario
    assert "No uses fechas de tablas de años anteriores" in usuario
    assert "Si la fuente web no trae el período vigente, dilo claramente." in usuario
    assert "Fuente web · no verificada" in usuario
    assert web.url_oficial in usuario
    assert "Cronograma Renta Anual 2024" not in usuario


@pytest.mark.asyncio
async def test_web_lenta_se_cancela_y_responde_con_corpus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider
    from app.rag.service import ProveedoresRAG, responder

    local = _fragmento_prueba()

    async def local_con_evidencia(*_args, **_kwargs):
        return Recuperacion([local])

    async def web_lenta(*_args, **_kwargs):
        await asyncio.sleep(5)
        raise AssertionError("La web debió cancelarse por el límite de tiempo")

    monkeypatch.setattr("app.rag.service.recuperar", local_con_evidencia)
    monkeypatch.setattr("app.rag.service.recuperar_web", web_lenta)
    monkeypatch.setattr("app.rag.service.TIEMPO_MAXIMO_WEB_SEGUNDOS", 0.01)
    monkeypatch.setattr(settings, "web_retrieval_enabled", True)
    llm = FakeLLMProvider(
        [
            {
                "respuesta": "Respuesta local [F1].",
                "citas": [{"fragmento_id": "F1", "cita_textual": local.texto}],
                "conflicto": False,
                "sin_evidencia": False,
            }
        ]
    )

    resultado = await responder(
        "consulta general",
        date(2026, 12, 12),
        ProveedoresRAG(llm, FakeEmbeddingProvider()),
        engine=object(),  # type: ignore[arg-type]
    )

    assert resultado["modo"] == "redactado"
    assert resultado["citas"][0]["origen"] == "corpus"


def test_fuentes_directas_cubren_tramites_cronograma_y_mef() -> None:
    fecha = date(2026, 12, 12)
    clave = _fuentes_directas("¿Cómo obtener la clave SOL?", fecha)
    ruc = _fuentes_directas("¿Qué es el RUC y cómo se inscribe?", fecha)
    renta = _fuentes_directas("Plazo de la declaración jurada anual de renta", fecha)
    mef = _fuentes_directas("Comunicados MEF de diciembre", fecha)
    comunicado = _fuentes_directas(
        "¿Qué establece el Comunicado N° 0025-2026-EF/50.01 del MEF?", fecha
    )

    assert clave[0][0] == "https://www.gob.pe/393-obtener-clave-sol"
    assert ruc[0][0] == "https://www.gob.pe/284-inscripcion-en-el-ruc"
    assert any("cObligacionMensual2026" in url for url, _ in _fuentes_directas(
        "Cronograma de vencimientos de este mes para RUC 0", fecha
    ))
    assert any("renta-anual-2026" in url for url, _ in renta)
    assert any("renta-anual-2025" in url for url, _ in renta)
    assert mef[0][0] == "https://www.mef.gob.pe/es/comunicados-e-instructivos"
    assert comunicado[0][0] == (
        "https://www.mef.gob.pe/contenidos/presu_publ/comunicados/"
        "Comunicado_0025_2026EF5001.pdf"
    )


@pytest.mark.asyncio
async def test_url_directa_conocida_se_descarga_antes_generica(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_retrieval_enabled", True)
    pregunta = "cronograma de vencimientos de este mes para RUC 0"
    directa = (
        "https://www.sunat.gob.pe/orientacion/cronogramas/"
        "2026/cObligacionMensual2026.html"
    )
    generica = "https://www.gob.pe/565-consultar-ruc"
    descargas: list[str] = []

    async def candidatas(_pregunta, _fecha, _maximo):
        return [(generica, "Consultar RUC"), (directa, "Cronograma SUNAT 2026")]

    async def descargar(url, _titulo):
        descargas.append(url)
        return "Cronograma 2026 con vencimientos según RUC", [], url

    monkeypatch.setattr("app.rag.web._urls_candidatas", candidatas)
    monkeypatch.setattr("app.rag.web._descargar_completo", descargar)

    await recuperar_web(pregunta, date(2026, 12, 12), maximo_paginas=1)

    assert descargas == [directa]

