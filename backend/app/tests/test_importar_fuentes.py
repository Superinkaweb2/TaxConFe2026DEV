"""Tests sin red del importador de fuentes (T4.9)."""

from __future__ import annotations

import importlib.util
import io
import sys
from pathlib import Path

import httpx
import pytest
import yaml
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def _importar_modulo():
    ruta = Path(__file__).parent.parent.parent / "scripts" / "importar_fuentes.py"
    spec = importlib.util.spec_from_file_location("importar_fuentes", ruta)
    modulo = importlib.util.module_from_spec(spec)
    sys.modules["importar_fuentes"] = modulo
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def importador():
    return _importar_modulo()


def _pdf(texto: str = "Hola mundo") -> bytes:
    writer = PdfWriter()
    pagina = writer.add_blank_page(width=612, height=792)
    fuente = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    referencia_fuente = writer._add_object(fuente)
    pagina[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): referencia_fuente})}
    )
    flujo = DecodedStreamObject()
    flujo.set_data(f"BT /F1 24 Tf 72 720 Td ({texto}) Tj ET".encode("latin-1"))
    pagina[NameObject("/Contents")] = writer._add_object(flujo)
    salida = io.BytesIO()
    writer.write(salida)
    return salida.getvalue()


def _crear_excel(ruta: Path, filas: list[tuple[str, str]]) -> Path:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Fuentes"
    hoja.append(["Fuente", "Enlace"])
    for titulo, url in filas:
        hoja.append([titulo, url])
    libro.save(ruta)
    return ruta


def _crear_sitios(ruta: Path, dominios: list[str] | None = None) -> Path:
    dominios = dominios or ["sunat.gob.pe", "gob.pe", "mef.gob.pe"]
    ruta.write_text(
        "dominios:\n" + "".join(f"  - {dominio}\n" for dominio in dominios),
        encoding="utf-8",
    )
    return ruta


def _cliente(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _ejecutar(
    importador,
    tmp_path: Path,
    filas: list[tuple[str, str]],
    handler,
    *,
    dominios: list[str] | None = None,
    dry_run: bool = False,
    navegador=None,
):
    excel = _crear_excel(tmp_path / "fuentes.xlsx", filas)
    sitios = _crear_sitios(tmp_path / "sitios.yaml", dominios)
    corpus = tmp_path / "oficial"
    reporte_path = tmp_path / "importar_fuentes.txt"
    cliente = None if dry_run else _cliente(handler)
    reporte = importador.ejecutar_importacion(
        excel,
        sitios,
        corpus,
        reporte_path,
        dry_run=dry_run,
        cliente=cliente,
        limitador=importador.Limitador(0),
        navegador=navegador,
    )
    if cliente is not None:
        cliente.close()
    return reporte, corpus, reporte_path


def _meta_completa(importador, titulo: str, url: str, **cambios) -> str:
    meta = {
        "nivel": 1,
        "tipo": "norma",
        "titulo": titulo,
        "numero": "RS 123-2024/SUNAT",
        "emisor": "SUNAT",
        "sigla": "RS 123-2024",
        "fecha_publicacion": "2024-01-02",
        "vigente_desde": "2024-01-03",
        "vigente_hasta": "",
        "url_oficial": url,
        "tema": "",
        "postura": "",
        "es_prueba": False,
        "verificado": False,
    }
    meta.update(cambios)
    return importador.generar_meta_yaml(meta)


class TestUrlYDominios:
    def test_normaliza_url(self, importador) -> None:
        normalizada = importador.normalizar_url(
            "  HTTPS://WWW.SUNAT.GOB.PE/nota/?x=1#fragmento  "
        )
        assert normalizada == "https://www.sunat.gob.pe/nota?x=1"

    def test_clave_ignora_www_barra_y_fragmento(self, importador) -> None:
        assert importador.clave_url(
            "https://www.sunat.gob.pe/nota/"
        ) == importador.clave_url("https://sunat.gob.pe/nota#fragmento")

    def test_dominio_permitido_y_lookalike(self, importador) -> None:
        assert importador.dominio_permitido(
            "charlas.sunat.gob.pe", ["sunat.gob.pe"]
        )
        assert importador.dominio_permitido("www.mef.gob.pe", ["mef.gob.pe"])
        assert not importador.dominio_permitido(
            "sunat.gob.pe.evil.com", ["sunat.gob.pe"]
        )
        assert not importador.dominio_permitido("example.com", ["sunat.gob.pe"])

    def test_url_invalida(self, importador) -> None:
        assert importador.normalizar_url("ftp://sunat.gob.pe/a.pdf") is None
        assert importador.normalizar_url("") is None


class TestMetadata:
    def test_informe_extrae_numero_y_nivel(self, importador) -> None:
        meta, pendientes = importador.inferir_metadata(
            "Informe 052-2018-SUNAT/7T0000",
            "https://www.sunat.gob.pe/legislacion/oficios/2018/i052.pdf",
        )
        assert meta["nivel"] == 2
        assert meta["tipo"] == "informe_sunat"
        assert meta["numero"] == "Informe 052-2018-SUNAT/7T0000"
        assert meta["emisor"] == "SUNAT"
        assert meta["verificado"] is False
        assert meta["fecha_publicacion"] == ""
        assert "fecha_publicacion" not in pendientes
        assert "vigente_desde" not in pendientes

    def test_rs_extrae_numero_sin_inventar_fecha(self, importador) -> None:
        meta, pendientes = importador.inferir_metadata(
            "RS 000047-2026/SUNAT",
            "https://www.sunat.gob.pe/legislacion/superin/2026/000047-2026.pdf",
        )
        assert meta["nivel"] == 1
        assert meta["tipo"] == "norma"
        assert meta["numero"] == "RS 000047-2026/SUNAT"
        assert meta["fecha_publicacion"] == ""
        assert "fecha_publicacion" not in pendientes

    def test_dleg_1669_toma_fecha_de_el_peruano(self, importador) -> None:
        meta, pendientes = importador.inferir_metadata(
            "D.Leg. 1669 (El Peruano, 28.09.2024), disposición sobre su vigencia",
            "https://www.congreso.gob.pe/Docs/dl-1669-2024-of.pdf",
        )
        assert meta["nivel"] == 1
        assert meta["tipo"] == "norma"
        assert meta["numero"] == "D.Leg. 1669"
        assert meta["fecha_publicacion"] == "2024-09-28"
        assert "vigente_desde" not in pendientes

    def test_faq_sunat_nivel_2_provisional(self, importador) -> None:
        meta, pendientes = importador.inferir_metadata(
            "Preguntas frecuentes – Detracciones",
            "https://orientacion.sunat.gob.pe/preguntas-frecuentes-detracciones",
        )
        assert meta["nivel"] == 2
        assert meta["tipo"] == "informe_sunat"
        assert meta["numero"] == ""
        assert "numero" not in pendientes
        assert "provisional" in meta["nota"]

    def test_varias_rs_quedan_pendientes(self, importador) -> None:
        meta, pendientes = importador.inferir_metadata(
            "RS 234-2005/SUNAT, art. 5 (texto según RS 011-2006/SUNAT)",
            "https://www.sunat.gob.pe/legislacion/superin/2006/011.htm",
        )
        assert meta["numero"] == ""
        assert "numero" not in pendientes

    def test_campos_pendientes_detecta_completar(self, importador) -> None:
        meta = {
            "nivel": 1,
            "tipo": "norma",
            "titulo": "Título",
            "numero": "RS 1-2024/SUNAT",
            "emisor": "SUNAT",
            "fecha_publicacion": "2024-01-01",
            "vigente_desde": "2024-01-01",
            "url_oficial": "https://www.sunat.gob.pe/a.pdf",
            "es_prueba": False,
            "verificado": False,
            "nota": "COMPLETAR",
        }
        assert "nota" in importador.campos_pendientes(meta)

    def test_opcionales_vacios_no_bloquean(self, importador) -> None:
        meta = {
            "nivel": 1,
            "tipo": "norma",
            "titulo": "Charla de prueba",
            "numero": "",
            "emisor": "",
            "fecha_publicacion": "",
            "vigente_desde": "",
            "vigente_hasta": "",
            "url_oficial": "",
            "archivo": "charlas/charla.pdf",
            "es_prueba": False,
            "verificado": False,
        }
        assert importador.campos_pendientes(meta) == []

    def test_pendiente_en_opcional_no_bloquea(self, importador) -> None:
        meta = {
            "nivel": 1,
            "tipo": "norma",
            "titulo": "Norma con datos por confirmar",
            "numero": "PENDIENTE",
            "emisor": "PENDIENTE",
            "fecha_publicacion": "PENDIENTE",
            "vigente_desde": "PENDIENTE",
            "url_oficial": "PENDIENTE",
            "archivo": "normas/archivo.pdf",
            "es_prueba": False,
            "verificado": False,
        }
        assert importador.campos_pendientes(meta) == []

    def test_pendiente_en_titulo_bloquea(self, importador) -> None:
        meta = {
            "nivel": 1,
            "tipo": "norma",
            "titulo": "PENDIENTE",
            "url_oficial": "https://www.sunat.gob.pe/a.pdf",
            "es_prueba": False,
            "verificado": False,
        }
        assert "titulo" in importador.campos_pendientes(meta)

    def test_archivo_local_no_bloquea_sin_url(self, importador, tmp_path: Path) -> None:
        pdf = tmp_path / "charla.pdf"
        pdf.write_bytes(_pdf("charla"))
        meta = {
            "nivel": 2,
            "tipo": "informe_sunat",
            "titulo": "Charla de prueba",
            "url_oficial": "",
            "es_prueba": False,
            "verificado": False,
        }
        assert importador.campos_pendientes(meta, pdf) == []

    def test_sin_url_ni_archivo_bloquea(self, importador) -> None:
        meta = {
            "nivel": 2,
            "tipo": "informe_sunat",
            "titulo": "Charla de prueba",
            "url_oficial": "",
            "es_prueba": False,
            "verificado": False,
        }
        assert "url_oficial" in importador.campos_pendientes(meta)

    def test_generar_meta_yaml_incluye_archivo(self, importador) -> None:
        texto = importador.generar_meta_yaml(
            {
                "nivel": 1,
                "tipo": "norma",
                "titulo": "Norma local",
                "archivo": "normas/norma.pdf",
                "es_prueba": False,
                "verificado": False,
            }
        )
        meta = yaml.safe_load(texto)
        assert meta["archivo"] == "normas/norma.pdf"


class TestRegistrarLocales:
    def test_crea_ficha_sin_adivinar_nivel_ni_tipo(
        self, importador, tmp_path: Path
    ) -> None:
        corpus = tmp_path / "oficial"
        corpus.mkdir()
        (corpus / "charla_detracciones_2026.pdf").write_bytes(_pdf("charla"))
        (corpus / "informe_089.pdf").write_bytes(_pdf("informe"))
        (corpus / "informe_089.meta.yaml").write_text(
            _meta_completa(
                importador,
                "Informe 089",
                "https://www.sunat.gob.pe/informe_089.pdf",
            ),
            encoding="utf-8",
        )

        reporte = importador.registrar_locales(
            corpus,
            tmp_path / "registro.txt",
            salida=lambda _texto: None,
        )

        assert len(reporte.fichas) == 1
        assert len(reporte.duplicados) == 1
        assert reporte.fichas[0].pendientes == ["nivel", "tipo"]
        ficha = yaml.safe_load(
            (corpus / "charla_detracciones_2026.meta.yaml").read_text(
                encoding="utf-8"
            )
        )
        assert ficha["titulo"] == "Charla detracciones 2026"
        assert ficha["nivel"] == "PENDIENTE"
        assert ficha["tipo"] == "PENDIENTE"
        assert ficha["archivo"] == "charla_detracciones_2026.pdf"
        assert ficha["url_oficial"] == "PENDIENTE"
        assert ficha["es_prueba"] is False
        assert ficha["verificado"] is False

    def test_no_sobrescribe_y_omite_no_usar(self, importador, tmp_path: Path) -> None:
        corpus = tmp_path / "oficial"
        corpus.mkdir()
        original = _meta_completa(
            importador,
            "Ya registrada",
            "https://www.sunat.gob.pe/ya.pdf",
        )
        (corpus / "ya.meta.yaml").write_text(original, encoding="utf-8")
        (corpus / "ya.pdf").write_bytes(_pdf("ya"))
        no_usar = corpus / "no_usar"
        no_usar.mkdir()
        (no_usar / "descartado.pdf").write_bytes(_pdf("no usar"))

        reporte = importador.registrar_locales(
            corpus,
            tmp_path / "registro.txt",
            salida=lambda _texto: None,
        )

        assert reporte.fichas == []
        assert (corpus / "ya.meta.yaml").read_text(encoding="utf-8") == original
        assert not (no_usar / "descartado.meta.yaml").exists()

    def test_corpus_inexistente_reporta_fallido(
        self, importador, tmp_path: Path
    ) -> None:
        reporte = importador.registrar_locales(
            tmp_path / "no_existe",
            tmp_path / "registro.txt",
            salida=lambda _texto: None,
        )

        assert len(reporte.fallidos) == 1
        assert "no existe" in reporte.fallidos[0].motivo


class TestDescargasSimuladas:
    def test_duplicado_por_url_normalizada(self, importador, tmp_path: Path) -> None:
        llamadas = []

        def handler(request: httpx.Request) -> httpx.Response:
            llamadas.append(str(request.url))
            return httpx.Response(
                200,
                headers={"content-type": "application/pdf"},
                content=_pdf(),
            )

        reporte, corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [
                ("Documento", "https://www.sunat.gob.pe/doc.pdf"),
                ("Documento repetido", "https://sunat.gob.pe/doc.pdf/#otra-parte"),
            ],
            handler,
        )
        assert len(llamadas) == 1
        assert len(reporte.descargados) == 1
        assert len(reporte.duplicados) == 1
        assert "duplicada" in reporte.duplicados[0].motivo
        assert len(list(corpus.glob("*.pdf"))) == 1

    def test_dominio_fuera_de_lista_no_descarga(
        self, importador, tmp_path: Path
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no debe hacerse ninguna petición")

        reporte, corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [("Fuente externa", "https://example.com/doc.pdf")],
            handler,
        )
        assert len(reporte.fuera_lista) == 1
        assert "example.com" in reporte.fuera_lista[0].motivo
        assert not list(corpus.iterdir())

    def test_pdf_guarda_archivo_y_meta(self, importador, tmp_path: Path) -> None:
        pdf = _pdf("Contenido del PDF")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, headers={"content-type": "application/pdf"}, content=pdf
            )

        reporte, corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [("Informe 052-2018-SUNAT/7T0000", "https://www.sunat.gob.pe/i052.pdf")],
            handler,
        )
        assert len(reporte.descargados) == 1
        pdfs = list(corpus.glob("*.pdf"))
        assert len(pdfs) == 1
        assert pdfs[0].read_bytes() == pdf

        meta = yaml.safe_load(
            (corpus / f"{pdfs[0].stem}.meta.yaml").read_text(encoding="utf-8")
        )
        assert meta["titulo"] == "Informe 052-2018-SUNAT/7T0000"
        assert meta["nivel"] == 2
        assert meta["tipo"] == "informe_sunat"
        assert meta["numero"] == "Informe 052-2018-SUNAT/7T0000"
        assert meta["url_oficial"] == "https://www.sunat.gob.pe/i052.pdf"
        assert meta["verificado"] is False

    def test_html_guarda_markdown_con_titulo(self, importador, tmp_path: Path) -> None:
        html = (
            "<html><head><title>Página de prueba</title>"
            "<style>.x{color:red}</style></head><body>"
            "<h1>Detracciones</h1><p>Texto de prueba</p>"
            "<script>no debe aparecer</script></body></html>"
        ).encode("utf-8")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                content=html,
            )

        reporte, corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [
                (
                    "Charla SUNAT – Detracciones",
                    "https://charlas.sunat.gob.pe/detracciones",
                )
            ],
            handler,
        )
        assert len(reporte.descargados) == 1
        markdown = list(corpus.glob("*.md"))
        assert len(markdown) == 1
        texto = markdown[0].read_text(encoding="utf-8")
        assert texto.startswith("# Charla SUNAT – Detracciones")
        assert "Detracciones" in texto
        assert "Texto de prueba" in texto
        assert "no debe aparecer" not in texto

        meta = yaml.safe_load(
            (corpus / f"{markdown[0].stem}.meta.yaml").read_text(encoding="utf-8")
        )
        assert meta["titulo"] == "Charla SUNAT – Detracciones"
        assert meta["verificado"] is False

    def test_error_404_se_reporta_y_continua(
        self, importador, tmp_path: Path
    ) -> None:
        pdf = _pdf("Válido")

        def handler(request: httpx.Request) -> httpx.Response:
            if "no-existe" in str(request.url):
                return httpx.Response(404)
            return httpx.Response(
                200, headers={"content-type": "application/pdf"}, content=pdf
            )

        reporte, corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [
                ("No existe", "https://www.sunat.gob.pe/no-existe.pdf"),
                ("Sí existe", "https://www.sunat.gob.pe/si-existe.pdf"),
            ],
            handler,
        )
        assert len(reporte.fallidos) == 1
        assert "404" in reporte.fallidos[0].motivo
        assert len(reporte.descargados) == 1
        assert len(list(corpus.glob("*.pdf"))) == 1

    def test_duplicado_por_sha_en_no_usar(self, importador, tmp_path: Path) -> None:
        pdf = _pdf("Mismo contenido")
        corpus = tmp_path / "oficial"
        no_usar = corpus / "no_usar"
        no_usar.mkdir(parents=True)
        (no_usar / "existente.pdf").write_bytes(pdf)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, headers={"content-type": "application/pdf"}, content=pdf
            )

        excel = _crear_excel(
            tmp_path / "fuentes.xlsx",
            [("Copia", "https://www.sunat.gob.pe/copia.pdf")],
        )
        sitios = _crear_sitios(tmp_path / "sitios.yaml")
        reporte = importador.ejecutar_importacion(
            excel,
            sitios,
            corpus,
            tmp_path / "importar_fuentes.txt",
            dry_run=False,
            cliente=_cliente(handler),
            limitador=importador.Limitador(0),
        )
        assert len(reporte.duplicados) == 1
        assert "sha256" in reporte.duplicados[0].motivo
        assert len(list(corpus.glob("*.pdf"))) == 0

    def test_reintenta_dos_veces(self, importador, tmp_path: Path) -> None:
        intentos = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal intentos
            intentos += 1
            if intentos < 3:
                return httpx.Response(500)
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                content=b"<html><body>Contenido valido</body></html>",
            )

        reporte, _corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [("Pagina", "https://www.sunat.gob.pe/pagina")],
            handler,
        )
        assert intentos == 3
        assert len(reporte.descargados) == 1

    def test_solo_reintenta_fuentes_sin_archivo(
        self, importador, tmp_path: Path
    ) -> None:
        corpus = tmp_path / "oficial"
        corpus.mkdir()
        meta_path = corpus / "documento.meta.yaml"
        meta_path.write_text(
            _meta_completa(
                importador,
                "Documento",
                "https://www.sunat.gob.pe/documento.pdf",
            ),
            encoding="utf-8",
        )

        assert importador.debe_reintentar_fuente(meta_path, corpus)
        (corpus / "documento.pdf").write_bytes(_pdf())
        assert not importador.debe_reintentar_fuente(meta_path, corpus)
        assert importador.debe_reintentar_fuente(None, corpus)

    def test_decision_de_playwright_solo_403_permitido_sin_archivo(
        self, importador
    ) -> None:
        assert importador.debe_usar_playwright(403, True, False)
        assert not importador.debe_usar_playwright(404, True, False)
        assert not importador.debe_usar_playwright(403, False, False)
        assert not importador.debe_usar_playwright(403, True, True)

    def test_403_visita_portada_toma_cookies_y_reintenta_como_navegador(
        self, importador, tmp_path: Path
    ) -> None:
        solicitudes: list[httpx.Request] = []
        url = "https://charlas.sunat.gob.pe/documento"

        def handler(request: httpx.Request) -> httpx.Response:
            solicitudes.append(request)
            if request.url.path == "/":
                return httpx.Response(
                    200,
                    headers={
                        "content-type": "text/html",
                        "set-cookie": "sesion=abc; Path=/; HttpOnly",
                    },
                    content=b"<html><body>Portada</body></html>",
                )
            intentos = sum(item.url.path == "/documento" for item in solicitudes)
            if intentos == 1:
                return httpx.Response(403)
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                content=b"<html><body>Contenido recuperado</body></html>",
            )

        reporte, corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [("Documento bloqueado", url)],
            handler,
            dominios=["sunat.gob.pe"],
        )

        assert len(reporte.descargados) == 1
        assert [str(item.url) for item in solicitudes] == [url, url.split("/documento")[0] + "/", url]
        portada = solicitudes[1]
        reintento = solicitudes[2]
        assert portada.headers["Accept"] == importador.ACCEPT_NAVEGADOR
        assert portada.headers["Accept-Language"].startswith("es-PE")
        assert portada.headers["Referer"] == "https://charlas.sunat.gob.pe/"
        assert reintento.headers["Referer"] == "https://charlas.sunat.gob.pe/"
        assert reintento.headers["Sec-Fetch-Mode"] == "navigate"
        assert reintento.headers["Cookie"] == "sesion=abc"
        assert "Contenido recuperado" in next(corpus.glob("*.md")).read_text(
            encoding="utf-8"
        )

    def test_403_persistentemente_bloqueado_usa_navegador_y_lo_cierra(
        self, importador, tmp_path: Path
    ) -> None:
        class NavegadorFalso:
            def __init__(self):
                self.llamadas = []
                self.cerrado = False

            def descargar(self, url: str, titulo: str):
                self.llamadas.append((url, titulo))
                return importador.ContenidoNavegador(
                    ".md",
                    f"# {titulo}\n\nTexto visible de Edge\n".encode("utf-8"),
                    url,
                )

            def close(self):
                self.cerrado = True

        navegador = NavegadorFalso()

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(403)

        reporte, corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [("Página bloqueada", "https://emprender.sunat.gob.pe/pagina")],
            handler,
            navegador=navegador,
        )

        assert len(reporte.descargados) == 1
        assert len(navegador.llamadas) == 1
        assert navegador.cerrado
        assert "Texto visible de Edge" in next(corpus.glob("*.md")).read_text(
            encoding="utf-8"
        )

    def test_sin_playwright_informa_instalacion_y_continua(
        self, importador, tmp_path: Path, monkeypatch
    ) -> None:
        navegador = importador.DescargadorPlaywright()

        def sin_dependencia():
            raise ImportError("No module named playwright")

        monkeypatch.setattr(
            navegador, "_cargar_sync_playwright", sin_dependencia
        )

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(403)

        reporte, corpus, _ = _ejecutar(
            importador,
            tmp_path,
            [
                ("Primera", "https://emprender.sunat.gob.pe/primera"),
                ("Segunda", "https://emprender.sunat.gob.pe/segunda"),
            ],
            handler,
            navegador=navegador,
        )

        assert len(reporte.fallidos) == 2
        assert all(
            "python -m pip install -e" in item.motivo
            for item in reporte.fallidos
        )
        assert all("msedge" in item.motivo for item in reporte.fallidos)
        assert not list(corpus.glob("*.md"))

    def test_playwright_reutiliza_un_edge_y_extrae_pdf_y_texto_visible(
        self, importador, monkeypatch
    ) -> None:
        pdf = _pdf("PDF desde Edge")

        class RespuestaFalsa:
            def __init__(self, url: str):
                self.url = url
                self.status = 200
                self.headers = {
                    "content-type": (
                        "application/pdf" if url.endswith(".pdf") else "text/html"
                    )
                }

            def body(self):
                return pdf

        class CuerpoFalso:
            def inner_text(self, timeout: int):
                assert timeout == 60_000
                return "Texto visible renderizado"

        class PaginaFalsa:
            def __init__(self, contexto):
                self.contexto = contexto
                self.cerrada = False

            def set_default_timeout(self, timeout: int):
                assert timeout == 60_000

            def on(self, _evento: str, _callback):
                return None

            def goto(self, url: str, **opciones):
                assert opciones["timeout"] == 60_000
                assert opciones["referer"].endswith("/")
                return RespuestaFalsa(url)

            def locator(self, selector: str):
                assert selector == "body"
                return CuerpoFalso()

            def close(self):
                assert not self.cerrada
                self.cerrada = True
                self.contexto.activas -= 1

        class ContextoFalso:
            def __init__(self):
                self.activas = 0
                self.maximo_activas = 0
                self.paginas = []
                self.cerrado = False

            def new_page(self):
                self.activas += 1
                self.maximo_activas = max(self.maximo_activas, self.activas)
                pagina = PaginaFalsa(self)
                self.paginas.append(pagina)
                return pagina

            def close(self):
                self.cerrado = True

        class ChromiumFalso:
            def __init__(self):
                self.lanzamientos = []
                self.navegador = None
                self.contexto = None

            def launch(self, channel: str, headless: bool):
                self.lanzamientos.append((channel, headless))
                contexto = ContextoFalso()
                self.contexto = contexto

                class NavegadorFalso:
                    def __init__(self):
                        self.cerrado = False

                    def new_context(self, **_opciones):
                        return contexto

                    def close(self):
                        self.cerrado = True

                self.navegador = NavegadorFalso()
                return self.navegador

        class GestorFalso:
            def __init__(self):
                self.chromium = ChromiumFalso()
                self.detenido = False

            def stop(self):
                self.detenido = True

        gestor = GestorFalso()

        class FabricaFalsa:
            def start(self):
                return gestor

        monkeypatch.setattr(
            importador.DescargadorPlaywright,
            "_cargar_sync_playwright",
            staticmethod(lambda: FabricaFalsa),
        )
        descargador = importador.DescargadorPlaywright()

        contenido_pdf = descargador.descargar(
            "https://charlas.sunat.gob.pe/archivo.pdf", "PDF bloqueado"
        )
        contenido_web = descargador.descargar(
            "https://emprender.sunat.gob.pe/pagina", "Web bloqueada"
        )
        descargador.close()

        assert gestor.chromium.lanzamientos == [("msedge", True)]
        assert contenido_pdf.extension == ".pdf"
        assert contenido_pdf.datos == pdf
        assert contenido_web.extension == ".md"
        assert b"Texto visible renderizado" in contenido_web.datos
        contexto = gestor.chromium.contexto
        navegador = gestor.chromium.navegador
        assert navegador.cerrado
        assert gestor.detenido
        assert contexto.cerrado
        assert len(contexto.paginas) == 2
        assert all(pagina.cerrada for pagina in contexto.paginas)
        assert contexto.maximo_activas == 1


class TestConfirmarLote:
    def _preparar_lote(self, importador, tmp_path: Path):
        corpus = tmp_path / "oficial"
        corpus.mkdir()
        excel = _crear_excel(
            tmp_path / "fuentes.xlsx",
            [
                ("Completa", "https://www.sunat.gob.pe/completa.pdf"),
                ("Con pendiente", "https://www.sunat.gob.pe/pendiente.pdf"),
                ("Con COMPLETAR", "https://www.sunat.gob.pe/completar.pdf"),
            ],
        )
        (corpus / "completa.meta.yaml").write_text(
            _meta_completa(
                importador,
                "Completa",
                "https://www.sunat.gob.pe/completa.pdf",
            ),
            encoding="utf-8",
        )
        (corpus / "pendiente.meta.yaml").write_text(
            _meta_completa(
                importador,
                "Con pendiente",
                "https://www.sunat.gob.pe/pendiente.pdf",
                nivel="PENDIENTE",
            ),
            encoding="utf-8",
        )
        (corpus / "completar.meta.yaml").write_text(
            _meta_completa(
                importador,
                "Con COMPLETAR",
                "https://www.sunat.gob.pe/completar.pdf",
                nota="COMPLETAR",
            ),
            encoding="utf-8",
        )
        return corpus, excel

    def test_confirmar_lote_solo_verifica_sin_pendientes(
        self, importador, tmp_path: Path
    ) -> None:
        corpus, excel = self._preparar_lote(importador, tmp_path)
        codigo = importador.ejecutar_confirmacion(
            excel,
            corpus,
            tmp_path / "importar_fuentes.txt",
            input_fn=lambda _prompt: "CONFIRMO",
            salida=lambda _texto: None,
        )
        assert codigo == 0

        completa = yaml.safe_load(
            (corpus / "completa.meta.yaml").read_text(encoding="utf-8")
        )
        pendiente = yaml.safe_load(
            (corpus / "pendiente.meta.yaml").read_text(encoding="utf-8")
        )
        completar = yaml.safe_load(
            (corpus / "completar.meta.yaml").read_text(encoding="utf-8")
        )
        assert completa["verificado"] is True
        assert pendiente["verificado"] is False
        assert completar["verificado"] is False

    def test_confirmar_lote_cancelado_no_cambia_nada(
        self, importador, tmp_path: Path
    ) -> None:
        corpus, excel = self._preparar_lote(importador, tmp_path)
        codigo = importador.ejecutar_confirmacion(
            excel,
            corpus,
            tmp_path / "importar_fuentes.txt",
            input_fn=lambda _prompt: "NO",
            salida=lambda _texto: None,
        )
        assert codigo == 0
        for meta_path in corpus.glob("*.meta.yaml"):
            meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
            assert meta["verificado"] is False

    def test_confirmar_lote_no_toca_metas_fuera_del_excel(
        self, importador, tmp_path: Path
    ) -> None:
        corpus, excel = self._preparar_lote(importador, tmp_path)
        (corpus / "ajena.meta.yaml").write_text(
            _meta_completa(
                importador,
                "Ajena",
                "https://www.sunat.gob.pe/ajena.pdf",
            ),
            encoding="utf-8",
        )
        importador.ejecutar_confirmacion(
            excel,
            corpus,
            tmp_path / "importar_fuentes.txt",
            input_fn=lambda _prompt: "CONFIRMO",
            salida=lambda _texto: None,
        )
        ajena = yaml.safe_load(
            (corpus / "ajena.meta.yaml").read_text(encoding="utf-8")
        )
        assert ajena["verificado"] is False
