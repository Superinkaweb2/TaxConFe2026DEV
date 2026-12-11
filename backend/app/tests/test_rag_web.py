"""Retrieval web opcional, efímero y seguro; no escribe verificación."""

from __future__ import annotations

from datetime import date
from uuid import UUID

import httpx
import pytest

from app.core.config import settings
from app.rag.retrieve import Fragmento, Recuperacion
from app.rag.validate import normalizar
from app.rag.web import (
    USER_AGENT,
    _dominio_permitido,
    _descargar_completo,
    _extraer_enlaces_html,
    _fragmentos_pagina,
    _fuentes_directas,
    _puntuar,
    _url_permitida,
    recuperar_web,
)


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
async def test_responder_usa_web_solo_si_local_no_tiene_evidencia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag.service import ProveedoresRAG, responder
    from app.rag.providers.fake import FakeEmbeddingProvider, FakeLLMProvider

    fragmento = Fragmento(
        id=1,
        fragmento_id="F1",
        fuente_id=UUID("00000000-0000-4000-8000-000000000001"),
        nivel=2,
        tipo="informe_sunat",
        titulo="SUNAT",
        numero=None,
        sigla=None,
        referencia="Nov-2026",
        texto="Nov-2026 4 y 5 22 Dic " + ("evidencia " * 20),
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

    async def local_sin_evidencia(*_args, **_kwargs):
        return Recuperacion([], motivo_abstencion="SIN_FRAGMENTOS")

    async def web_con_evidencia(*_args, **_kwargs):
        return Recuperacion([fragmento], motivo_abstencion=None)

    async def no_debe_llamar_web(*_args, **_kwargs):
        raise AssertionError("No debe llamar web si local tiene evidencia")

    monkeypatch.setattr("app.rag.service.recuperar", local_sin_evidencia)
    monkeypatch.setattr("app.rag.service.recuperar_web", web_con_evidencia)
    monkeypatch.setattr(settings, "web_retrieval_enabled", True)

    llm = FakeLLMProvider(
        [
            {
                "respuesta": "Respuesta sostenida [F1].",
                "citas": [{"fragmento_id": "F1", "cita_textual": fragmento.texto[:100]}],
                "conflicto": False,
                "sin_evidencia": False,
            }
        ]
    )
    resultado = await responder(
        "RUC termina en 4",
        date(2026, 12, 10),
        ProveedoresRAG(llm, FakeEmbeddingProvider()),
    )
    assert resultado["modo"] == "redactado"
    assert resultado["citas"][0]["url_oficial"].startswith("https://www.sunat.gob.pe")

    async def local_con_evidencia(*_args, **_kwargs):
        return Recuperacion([fragmento], motivo_abstencion=None)

    monkeypatch.setattr("app.rag.service.recuperar", local_con_evidencia)
    monkeypatch.setattr("app.rag.service.recuperar_web", no_debe_llamar_web)
    llm_local = FakeLLMProvider(
        [
            {
                "respuesta": "Respuesta local [F1].",
                "citas": [{"fragmento_id": "F1", "cita_textual": fragmento.texto[:100]}],
                "conflicto": False,
                "sin_evidencia": False,
            }
        ]
    )
    resultado_local = await responder(
        "RUC termina en 4",
        date(2026, 12, 10),
        ProveedoresRAG(llm_local, FakeEmbeddingProvider()),
    )
    assert resultado_local["modo"] == "redactado"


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
