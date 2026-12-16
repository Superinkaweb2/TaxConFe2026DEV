"""Descubrimiento acotado de secciones dentro de dominios oficiales.

No usa IA ni escribe en la base de datos. Lee portadas y menús, respeta
``robots.txt``, limita profundidad/peticiones y conserva un índice en memoria
con vencimiento (TTL). El índice es solo una ayuda de navegación: toda URL
devuelta se valida otra vez con el filtro de dominios permitidos de ``web``.
"""

from __future__ import annotations

import asyncio
import difflib
import heapq
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Awaitable, Callable
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.rag.validate import normalizar

USER_AGENT = "TaxConFe/1.0 (+RAG section discovery; human review)"
MAX_PAGINAS = 10
MAX_PROFUNDIDAD = 2
# Los menús oficiales pueden tener cientos de enlaces con texto (la portada de
# SBS tiene más de 300); recortarlos dejaba fuera las secciones temáticas
# (tasas, tipo de cambio, estadísticas).
MAX_ENLACES_POR_PAGINA = 400
# Portadas encoladas para el descubrimiento: una por dominio permitido.
MAX_ENTRADAS = 12
MAX_SECCIONES = 4000
MAX_BYTES = 2_000_000
TTL_SEGUNDOS = 6 * 60 * 60
UMBRAL_SECCION = 2.5

EXTENSIONES_NO_PAGINA = {
    ".css", ".js", ".mjs", ".map", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".svg", ".ico", ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".webm",
    ".zip", ".rar", ".7z", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
}
PARTES_EXCLUIDAS = ("javascript:", "mailto:", "tel:", "data:", "logout", "log-out", "salir")
# Almacenes de archivos: se permiten como origen de documentos, pero no se
# rastrean como si fueran portadas con menú.
DOMINIOS_SIN_PORTADA = ("cdn.www.gob.pe",)
# Orden de rastreo: primero los dominios más consultados.
PRIORIDAD_DOMINIOS = ("sunat.gob.pe", "gob.pe", "sbs.gob.pe", "mef.gob.pe")
# Páginas descargadas en paralelo por tanda: acorta el tiempo del rastreo sin
# ampliar el número de páginas ni la profundidad.
CONCURRENCIA_DESCUBRIMIENTO = 6
# Tiempo máximo del rastreo: si se agota, se conserva lo descubierto hasta ese
# momento en lugar de perderlo todo.
TIEMPO_MAXIMO_DESCUBRIMIENTO = 12.0
# Tokens técnicos de URL (no son palabras del idioma): se ignoran al leer la
# ruta de una sección porque no describen su tema.
TOKENS_TECNICOS_URL = {
    "www", "http", "https", "index", "html", "htm", "php", "aspx", "asp",
    "pdf", "file", "upload", "document", "docs", "default", "home",
}
# Umbral de similitud difusa (caracteres) para tolerar errores de escritura.
# No depende del idioma: es una proporción de coincidencia entre caracteres.
UMBRAL_SIMILITUD = 0.78
# Ponderación de la cobertura: 100% de la descripción de la sección vale 4.0.
# Con esto, el umbral de enlace directo (3.2) exige ~80% de cobertura.
PESO_COBERTURA = 4.0
# Un segmento de ruta de una sola palabra («general», «empresas») es una
# carpeta, no un tema: por sí solo no identifica una sección y pesa menos.
PESO_RUTA_SIMPLE = 0.6
TITULOS_GENERICOS = {
    "inicio", "leer mas", "ver mas", "ver todos", "ver todas", "conocer mas",
    "ir", "click aqui", "aqui", "menu", "cerrar", "compartir",
}

# Atajos sembrados leyendo el menú real de SUNAT/gob.pe. No sustituyen al
# descubrimiento: son solo la primera comprobación barata y estable.
# El portal de SUNAT va primero: es la respuesta por defecto cuando la
# consulta pide «el enlace de SUNAT» sin precisar una sección.
URL_PORTAL_SUNAT = "https://www.sunat.gob.pe"
SECCIONES_CONOCIDAS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "Portal SUNAT",
        URL_PORTAL_SUNAT,
        (
            "sunat",
            "portal sunat",
            "sunat portal",
            "portal de sunat",
            "sunat.gob.pe",
            "www.sunat.gob.pe",
        ),
    ),
    (
        "Información institucional",
        "https://www.sunat.gob.pe/institucional/quienessomos/index.html",
        ("informacion institucional", "quienes somos", "institucional", "informacion general"),
    ),
    (
        "SUNAT rinde cuentas",
        "https://www.sunat.gob.pe/cuentassunat/index.html",
        ("rinde cuentas", "cuentas", "presupuesto"),
    ),
    (
        "Normas legales",
        "https://www.sunat.gob.pe/legislacion/general/index.html",
        ("normas legales", "legislacion"),
    ),
    (
        "Estadísticas y estudios",
        "https://www.sunat.gob.pe/estadisticasestudios/index.html",
        ("estadisticas", "estudios"),
    ),
    (
        "Índices y tasas",
        "https://www.sunat.gob.pe/indicestasas/index.html",
        ("indices", "tasas", "uit", "tim"),
    ),
    (
        "Padrones y notificaciones",
        "https://www.sunat.gob.pe/padronesnotificaciones/index.html",
        ("padrones", "notificaciones", "buenos contribuyentes"),
    ),
    (
        "Canales de atención y contacto",
        "https://www.sunat.gob.pe/institucional/contactenos/presencial_csc_servicios.html",
        ("contacto", "contactenos", "canales de atencion", "central de consultas", "atencion"),
    ),
    (
        "Libro de reclamaciones",
        "https://www.sunat.gob.pe/institucional/contactenos/libroReclamaciones/comoPresentar-reclamo-queja-sugerencia.html",
        ("libro de reclamaciones", "reclamo", "reclamos", "queja", "sugerencia"),
    ),
    (
        "Expediente Electrónico de Reclamaciones",
        "https://cdn.www.gob.pe/uploads/document/file/4885879/expediente_electronico_reclamacion.pdf?v=1690228213",
        (
            "expediente electronico de reclamaciones",
            "expediente electronico de reclamo",
            "expediente electronico",
            "expediente de reclamaciones",
            "formulario de reclamaciones",
        ),
    ),
    (
        "Obtener clave SOL",
        "https://www.gob.pe/393-obtener-clave-sol",
        ("clave sol", "clave", "sol"),
    ),
    (
        "Consulta RUC",
        "https://www.gob.pe/565-consultar-ruc",
        ("consulta ruc", "consultar ruc", "ruc"),
    ),
    (
        "Centro de Servicios Virtual",
        "https://centrovirtual.sunat.gob.pe",
        ("centro de servicios virtual", "servicios virtuales"),
    ),
)

_ALIAS = {
    "contacto": {"contactenos", "atencion", "canales"},
    "contactenos": {"contacto", "atencion", "canales"},
    "atencion": {"contacto", "contactenos", "canales"},
    "reclamo": {"reclamaciones", "reclamos", "queja", "sugerencia"},
    "reclamaciones": {"reclamo", "reclamos", "queja", "sugerencia"},
    "institucional": {"institucion", "quienes", "somos"},
    "informacion": {"informes", "info"},
    "clave": {"sol", "clavesol"},
    "sol": {"clave", "clavesol"},
    "clavesol": {"clave", "sol"},
    "cronograma": {"vencimientos", "calendario", "obligaciones"},
    "vencimientos": {"cronograma", "calendario", "plazos"},
    "tramites": {"servicios", "tramite"},
    "servicios": {"tramites", "servicio"},
}


@dataclass(frozen=True)
class Seccion:
    """Sección oficial con su descripción textual.

    ``alias`` y ``palabras_clave`` son alternativas al nombre visible: cada
    una se compara con la consulta como una descripción propia (no se suman
    entre sí), de modo que tener muchos alias no penaliza a la sección.
    """

    titulo: str
    url: str
    nivel: int = 0
    origen: str = "descubierta"
    alias: tuple[str, ...] = ()
    palabras_clave: tuple[str, ...] = ()


class _ExtractorEnlaces(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._dentro_de_enlace = False
        self._href = ""
        self._texto: list[str] = []
        self.enlaces: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        self._dentro_de_enlace = True
        self._href = dict(attrs).get("href") or ""
        self._texto = []

    def handle_data(self, data: str) -> None:
        if self._dentro_de_enlace:
            self._texto.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() != "a" or not self._dentro_de_enlace:
            return
        texto = re.sub(r"\s+", " ", " ".join(self._texto)).strip()
        if self._href and texto:
            self.enlaces.append((texto, self._href))
        self._dentro_de_enlace = False
        self._href = ""
        self._texto = []


def _url_sin_ancla(url: str) -> str:
    partes = urlsplit(url.strip())
    return urlunsplit((partes.scheme, partes.netloc, partes.path, partes.query, ""))


def _host_permitido(host: str, dominios: tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".").removeprefix("www.")
    return any(host == dominio or host.endswith("." + dominio) for dominio in dominios)


def _url_segura(url: str, dominios: tuple[str, ...]) -> str | None:
    """Normaliza a HTTPS y descarta anclas, hosts ajenos y binarios."""
    try:
        partes = urlsplit(url.strip())
    except ValueError:
        return None
    if not partes.hostname:
        return None
    if partes.scheme == "http":
        partes = partes._replace(scheme="https")
    if partes.scheme != "https":
        return None
    if not _host_permitido(partes.hostname, dominios):
        return None
    if partes.port not in (None, 443):
        return None
    extension = partes.path.lower().rsplit("/", 1)[-1]
    if any(extension.endswith(sufijo) for sufijo in EXTENSIONES_NO_PAGINA):
        return None
    return _url_sin_ancla(urlunsplit(partes))


def extraer_enlaces(
    html: str,
    url_base: str,
    *,
    dominios: tuple[str, ...] | None = None,
) -> list[tuple[str, str]]:
    """Devuelve ``(texto_visible, url)`` sin anclas y solo de dominios válidos."""
    if dominios is None:
        from app.rag.web import _dominios_permitidos

        dominios = _dominios_permitidos()
    parser = _ExtractorEnlaces()
    try:
        parser.feed(html)
    except Exception:
        return []

    base = _url_sin_ancla(url_base)
    vistos: set[tuple[str, str]] = set()
    resultado: list[tuple[str, str]] = []
    for texto, href in parser.enlaces:
        texto = re.sub(r"\s+", " ", texto).strip()
        if not texto or len(texto) > 140:
            continue
        href = href.strip()
        if not href or any(parte in href.lower() for parte in PARTES_EXCLUIDAS):
            continue
        if href.startswith("#"):
            url = base
        else:
            try:
                url = _url_segura(urljoin(base, href), dominios)
            except ValueError:
                continue
            if not url:
                continue
        clave = (normalizar(texto), url)
        if clave in vistos:
            continue
        vistos.add(clave)
        resultado.append((texto, url))
    return resultado


def _prioridad_url(url: str) -> int:
    ruta = normalizar(urlsplit(url).path.replace("-", " ").replace("_", " "))
    prioridad = 0
    for termino in (
        "institucional", "contactenos", "contacto", "orientacion", "tramites",
        "servicios", "cronograma", "reclamo", "clave", "sol", "noticias",
        "campanas", "informes", "publicaciones", "enlaces", "legislacion",
    ):
        if termino in ruta:
            prioridad -= 1
    if not urlsplit(url).path or urlsplit(url).path == "/":
        prioridad += 2
    return prioridad


def _tokens_texto(texto: str) -> list[str]:
    """Tokens alfanuméricos normalizados del texto.

    No se descarta ninguna palabra por idioma: solo se omiten los caracteres
    sueltos (una letra no es una palabra). Las palabras sobrantes de la
    consulta no penalizan, así que no hace falta ninguna lista de muletillas.
    """
    return [
        token
        for token in re.findall(r"[a-z0-9]+", normalizar(texto))
        if len(token) >= 2
    ]


def tokens_significativos(texto: str) -> list[str]:
    """Tokens del texto tal como aparecen (sin filtrar por idioma)."""
    return _tokens_texto(texto)


def tokens_relevantes(texto: str) -> set[str]:
    """Tokens canónicos del texto; no depende de listas de palabras vacías."""
    return {_canonical(token) for token in _tokens_texto(texto)}


def _canonical(token: str) -> str:
    """Forma singular estable de un token (``tasas``→``tasa``, ``intereses``→``inter``).

    Se aplica igual a la consulta y a la sección, de modo que el plural y el
    singular se reconocen sin depender de reglas por palabra.
    """
    actual = token
    for _ in range(3):
        if len(actual) > 5 and actual.endswith("es"):
            actual = actual[:-2]
        elif len(actual) > 4 and actual.endswith("s"):
            actual = actual[:-1]
        else:
            break
    return actual


def _variantes(token: str) -> set[str]:
    """Token canónico y sus sinónimos de dominio, también canonicalizados."""
    base = {token}
    base.update(_ALIAS.get(token, set()))
    base.update(_ALIAS.get(_canonical(token), set()))
    return {_canonical(variante) for variante in base}


def _similitud(uno: str, otro: str) -> float:
    """Similitud por caracteres (distancia de edición aproximada).

    Solo se comparan palabras de longitudes comparables: así un error de
    escritura («sunnat»/«sunat») coincide, pero una palabra corta no casa con
    una ruta larga que la contiene («tasas»/«indicestasas»).
    """
    diferencia = abs(len(uno) - len(otro))
    if diferencia > max(1, min(len(uno), len(otro)) // 3):
        return 0.0
    return difflib.SequenceMatcher(None, uno, otro).ratio()


def _coincidencia_token(
    token_desc: str,
    consulta_tokens: list[str],
    consulta_canon: set[str],
) -> tuple[float, set[str]]:
    """Mejor coincidencia de una palabra de la descripción dentro de la consulta.

    Devuelve ``(cobertura 0..1, palabras de la consulta que la cubrieron)``.
    Tolera errores de escritura (similitud difusa) y palabras pegadas
    («clavesol», «linkdesunat»). Las palabras de más de la consulta nunca
    penalizan.
    """
    variantes = _variantes(token_desc)
    if variantes & consulta_canon:
        return 1.0, set(variantes) & consulta_canon

    # Palabra pegada: la descripción aparece dentro de una palabra de la
    # consulta («sunat» dentro de «linkdesunat»).
    for palabra in consulta_tokens:
        if len(token_desc) >= 4 and token_desc in palabra:
            return 1.0, {palabra}

    # Error de escritura: similitud por caracteres. Solo para palabras de
    # cuatro letras o más, para no confundir términos cortos.
    canonico = _canonical(token_desc)
    if len(canonico) >= 4:
        mejor = 0.0
        mejor_palabra = ""
        for palabra in consulta_canon:
            ratio = _similitud(canonico, palabra)
            if ratio > mejor:
                mejor = ratio
                mejor_palabra = palabra
        if mejor_palabra and mejor >= UMBRAL_SIMILITUD:
            return mejor, {mejor_palabra}
    return 0.0, set()


def _cobertura_label(
    tokens_label: list[str],
    consulta_tokens: list[str],
    consulta_canon: set[str],
) -> tuple[float, set[str]]:
    """Fracción de la descripción de la sección cubierta por la consulta."""
    if not tokens_label:
        return 0.0, set()

    # La descripción puede venir pegada en la consulta («clave sol» → «clavesol»).
    unido = "".join(tokens_label)
    if len(unido) >= 4:
        for palabra in consulta_tokens:
            if palabra == unido or (len(palabra) > len(unido) and unido in palabra):
                return 1.0, {palabra}
            if len(palabra) >= 4:
                ratio = _similitud(unido, palabra)
                if ratio >= UMBRAL_SIMILITUD:
                    return ratio, {palabra}

    total = 0.0
    usadas: set[str] = set()
    for token in tokens_label:
        cobertura, palabras = _coincidencia_token(
            token, consulta_tokens, consulta_canon
        )
        total += cobertura
        usadas.update(palabras)
    return total / len(tokens_label), usadas


def _segmentos_ruta(url: str) -> list[str]:
    """Segmentos con contenido temático de la ruta de la sección.

    Solo se descartan tokens técnicos de URL (extensiones y carpetas de
    servicio); el nombre del dominio no se usa: no describe el tema.
    """
    segmentos: list[str] = []
    for parte in urlsplit(url).path.split("/"):
        if not parte:
            continue
        palabras = [
            token
            for token in _tokens_texto(parte.replace("-", " ").replace("_", " "))
            if token not in TOKENS_TECNICOS_URL and not token.isdigit()
        ]
        if palabras:
            segmentos.append(" ".join(palabras))
    return segmentos


def _etiquetas_descripcion(seccion: Seccion) -> list[tuple[list[str], bool]]:
    """Descripción de la sección: nombre, alias, palabras clave y ruta.

    Cada etiqueta es una alternativa (no se suman entre sí): así una sección
    con muchos alias no queda penalizada por los alias no mencionados. El
    booleano indica si la etiqueta viene de la ruta de la URL.
    """
    etiquetas: list[tuple[list[str], bool]] = []

    def agregar(texto: str, es_ruta: bool = False) -> None:
        tokens = _tokens_texto(texto)
        if tokens:
            etiquetas.append((tokens, es_ruta))

    agregar(seccion.titulo)
    for alias in seccion.alias:
        agregar(alias)
    for clave in seccion.palabras_clave:
        agregar(clave)
    for segmento in _segmentos_ruta(seccion.url):
        agregar(segmento, es_ruta=True)
    return etiquetas


def _es_portal(seccion: Seccion) -> bool:
    return seccion.url.rstrip("/") == URL_PORTAL_SUNAT


def _tokens_portal() -> set[str]:
    """Tokens que identifican al portal de SUNAT (sirven de desempate)."""
    for titulo, url, alias in SECCIONES_CONOCIDAS:
        if url == URL_PORTAL_SUNAT:
            return {_canonical(token) for token in _tokens_texto(
                f"{titulo} {' '.join(alias)}"
            )}
    return set()


def _puntuar_detalle(consulta: str, seccion: Seccion) -> tuple[float, set[str], int]:
    """Puntuación por cobertura de la descripción de la sección.

    Devuelve ``(puntuación, palabras de la consulta que identificaron la
    sección, cantidad de palabras de la etiqueta que ganó)``. Se mide cuánto
    de la **descripción** de la sección (nombre, alias, palabras clave y ruta
    temática) queda cubierto por la consulta, no al revés: las palabras
    sobrantes de la consulta no penalizan. Un segmento de ruta de una sola
    palabra («general») pesa menos porque es una carpeta, no un tema.
    """
    consulta_tokens = _tokens_texto(consulta)
    if not consulta_tokens:
        return 0.0, set(), 0
    consulta_canon = {_canonical(token) for token in consulta_tokens}

    mejor_cobertura = 0.0
    mejor_usadas: set[str] = set()
    mejor_palabras = 0
    for tokens_label, es_ruta in _etiquetas_descripcion(seccion):
        cobertura, usadas = _cobertura_label(
            tokens_label, consulta_tokens, consulta_canon
        )
        if es_ruta and len(tokens_label) == 1:
            cobertura *= PESO_RUTA_SIMPLE
        if cobertura > mejor_cobertura:
            mejor_cobertura = cobertura
            mejor_usadas = usadas
            mejor_palabras = len(tokens_label)
    if mejor_cobertura <= 0:
        return 0.0, set(), 0

    if len(consulta_canon) == 1 and mejor_cobertura >= UMBRAL_SIMILITUD:
        # Una sola palabra identifica la sección: no se descuenta por las
        # demás palabras de su nombre ni de su ruta.
        mejor_cobertura = 1.0
    return PESO_COBERTURA * mejor_cobertura, mejor_usadas, mejor_palabras


def puntuar_seccion(consulta: str, seccion: Seccion) -> float:
    """Similitud determinista por cobertura de la descripción; nunca usa LLM.

    La cobertura se mide sobre la descripción de la sección (nombre visible,
    alias, palabras clave y ruta temática). Una consulta con palabras de más
    («dame el link de SUNAT, rápido») no pierde puntos, y los errores de
    escritura («sunnat», «clavesol») se toleran con similitud por caracteres.
    """
    puntuacion, _usadas, _palabras = _puntuar_detalle(consulta, seccion)
    return puntuacion


def buscar_secciones(
    consulta: str,
    secciones: tuple[Seccion, ...] | list[Seccion] | None = None,
    *,
    maximo: int = 5,
    umbral: float = UMBRAL_SECCION,
    minimo_palabras_descripcion: int = 1,
) -> list[tuple[float, Seccion]]:
    """Ordena secciones por cobertura de su descripción; solo coincidencias claras.

    Desempate: a igual puntuación gana la sección más específica (la que
    identificó con palabras propias) y, si todo es igual, el portal de SUNAT
    queda por delante porque es la respuesta genérica.

    ``minimo_palabras_descripcion`` exige que la etiqueta que identificó la
    sección tenga al menos esa cantidad de palabras: sirve para separar
    «pide el enlace de X» (descripción de varias palabras) de una consulta de
    contenido que solo menciona un tema.
    """
    candidatas = tuple(secciones) if secciones is not None else secciones_semilla()
    tokens_portal = _tokens_portal()
    puntuadas: list[tuple[float, int, int, Seccion]] = []
    for seccion in candidatas:
        puntuacion, usadas, palabras = _puntuar_detalle(consulta, seccion)
        if puntuacion < umbral or palabras < minimo_palabras_descripcion:
            continue
        es_portal = _es_portal(seccion)
        especificidad = 0 if es_portal else len(usadas - tokens_portal)
        puntuadas.append(
            (puntuacion, especificidad, 0 if es_portal else 1, seccion)
        )
    puntuadas.sort(
        key=lambda item: (
            -item[0],
            -item[1],
            item[2],
            item[3].titulo.lower(),
            item[3].url,
        )
    )
    return [(puntuacion, seccion) for puntuacion, _esp, _portal, seccion in puntuadas[:maximo]]


def secciones_semilla() -> tuple[Seccion, ...]:
    return tuple(
        Seccion(
            titulo=titulo,
            url=url,
            nivel=0,
            origen="semilla",
            alias=tuple(alias),
        )
        for titulo, url, alias in SECCIONES_CONOCIDAS
    )


_ROBOTS: dict[str, tuple[float, object | None]] = {}


async def _robots_permite(url: str) -> bool:
    """Comprueba robots.txt; si no se puede leer, no bloquea la portada."""
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        return False
    ahora = time.monotonic()
    guardado = _ROBOTS.get(host)
    if guardado is not None and ahora - guardado[0] < TTL_SEGUNDOS:
        parser = guardado[1]
        if parser is None:
            return True
        return bool(parser.can_fetch(USER_AGENT, url))  # type: ignore[attr-defined]

    from urllib.robotparser import RobotFileParser

    parser: RobotFileParser | None = RobotFileParser()
    try:
        async with httpx.AsyncClient(
            timeout=6.0,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            respuesta = await client.get(f"https://{host}/robots.txt")
            if respuesta.status_code == 200 and respuesta.text.strip():
                parser.parse(respuesta.text.splitlines())
            else:
                parser = None
    except (httpx.HTTPError, OSError, ValueError):
        parser = None
    _ROBOTS[host] = (ahora, parser)
    return parser is None or parser.can_fetch(USER_AGENT, url)


async def _fetch_html(url: str) -> str | None:
    """Descarga HTML con límites; no sigue redirecciones fuera de la lista."""
    from app.rag.web import _dns_publico, _url_permitida

    if not _url_permitida(url):
        return None
    actual = url
    try:
        async with httpx.AsyncClient(
            timeout=8.0,
            follow_redirects=False,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "es-PE,es;q=0.9",
            },
        ) as client:
            for _redireccion in range(3):
                host = urlsplit(actual).hostname
                if not host or not await _dns_publico(host):
                    return None
                respuesta = await client.get(actual)
                if respuesta.status_code in {301, 302, 303, 307, 308}:
                    destino = respuesta.headers.get("location")
                    if not destino:
                        return None
                    actual = urljoin(actual, destino)
                    if actual.lower().startswith("http://"):
                        actual = "https://" + actual[len("http://") :]
                    if not _url_permitida(actual):
                        return None
                    continue
                respuesta.raise_for_status()
                if len(respuesta.content) > MAX_BYTES:
                    return None
                return respuesta.text
    except (httpx.HTTPError, OSError, ValueError, UnicodeError):
        return None
    return None


def _entradas(dominios: tuple[str, ...]) -> list[str]:
    """Portadas por las que se descubre el menú de cada dominio permitido.

    Cada dominio permitido recibe al menos su portada para que sus secciones
    entren al índice. Los almacenes de archivos (CDN) no se rastrean: sus
    documentos se descubren por los enlaces publicados en las páginas oficiales.
    El orden es el de uso real (SUNAT, gob.pe, SBS y luego el resto) para que,
    si el rastreo se corta por tiempo, queden las secciones más consultadas.
    """
    entradas: list[str] = []
    dominios_ordenados = sorted(
        dominios,
        key=lambda dominio: (
            PRIORIDAD_DOMINIOS.index(dominio)
            if dominio in PRIORIDAD_DOMINIOS
            else len(PRIORIDAD_DOMINIOS),
        ),
    )
    for dominio in dominios_ordenados:
        if dominio in DOMINIOS_SIN_PORTADA:
            continue
        if dominio == "sunat.gob.pe":
            entradas.append("https://www.sunat.gob.pe/")
        elif dominio == "gob.pe":
            entradas.extend(["https://www.gob.pe/sunat", "https://www.gob.pe/"])
        elif dominio == "mef.gob.pe":
            entradas.append("https://www.mef.gob.pe/")
        elif dominio == "sbs.gob.pe":
            entradas.append("https://www.sbs.gob.pe/")
        else:
            entradas.append(f"https://www.{dominio}/")
    return entradas


async def _cargar_pagina(
    url: str, fetch: Callable[[str], Awaitable[str | None]]
) -> str | None:
    """Descarga una página respetando ``robots.txt``; ``None`` si no se puede."""
    if not await _robots_permite(url):
        return None
    return await fetch(url)


async def descubrir_secciones(
    dominios: tuple[str, ...] | None = None,
    *,
    max_paginas: int = MAX_PAGINAS,
    max_profundidad: int = MAX_PROFUNDIDAD,
    fetch: Callable[[str], Awaitable[str | None]] | None = None,
    tiempo_maximo: float = TIEMPO_MAXIMO_DESCUBRIMIENTO,
) -> tuple[Seccion, ...]:
    """Crawl acotado de portadas/menús; devuelve un índice de secciones.

    El rastreo se detiene al agotarse ``tiempo_maximo`` conservando lo ya
    descubierto: es preferible un índice parcial de los dominios prioritarios
    que ningún índice por haber agotado el tiempo.
    """
    if dominios is None:
        from app.rag.web import _dominios_permitidos

        dominios = _dominios_permitidos()
    dominios = tuple(dict.fromkeys(d.lower().removeprefix("www.") for d in dominios))
    if not dominios:
        return secciones_semilla()
    fetch = fetch or _fetch_html
    inicio = time.monotonic()

    secciones: list[Seccion] = list(secciones_semilla())
    procesadas: set[str] = set()
    encoladas: set[str] = set()
    cola: list[tuple[int, int, int, str]] = []
    for indice, url in enumerate(_entradas(dominios)):
        if url not in encoladas:
            heapq.heappush(cola, (0, _prioridad_url(url), indice, url))
            encoladas.add(url)
        if indice >= MAX_ENTRADAS:
            break

    descargadas = 0
    while cola and descargadas < max(1, max_paginas):
        # Las páginas de una tanda se descargan en paralelo; el orden del
        # resultado sigue siendo determinista (se respeta el orden de la cola).
        tanda: list[tuple[int, str]] = []
        while (
            cola
            and len(tanda) < CONCURRENCIA_DESCUBRIMIENTO
            and descargadas + len(tanda) < max(1, max_paginas)
        ):
            profundidad, _prioridad, _orden, url = heapq.heappop(cola)
            if url in procesadas:
                continue
            procesadas.add(url)
            tanda.append((profundidad, url))
        if not tanda:
            break
        if time.monotonic() - inicio >= tiempo_maximo:
            break
        descargadas += len(tanda)

        paginas = await asyncio.gather(
            *(_cargar_pagina(url, fetch) for _profundidad, url in tanda)
        )

        for (profundidad, url), html in zip(tanda, paginas):
            if not html:
                continue
            enlaces = extraer_enlaces(html, url, dominios=dominios)
            if len(enlaces) > MAX_ENLACES_POR_PAGINA:
                enlaces = enlaces[:MAX_ENLACES_POR_PAGINA]
            for texto, destino in enlaces:
                if normalizar(texto) in TITULOS_GENERICOS:
                    continue
                secciones.append(
                    Seccion(
                        titulo=texto,
                        url=destino,
                        nivel=profundidad,
                        origen="menu" if destino == _url_sin_ancla(url) else "descubierta",
                    )
                )
                if destino == _url_sin_ancla(url):
                    continue
                if profundidad >= max_profundidad:
                    continue
                if destino in procesadas or destino in encoladas:
                    continue
                if len(encoladas) >= max_paginas * 4:
                    continue
                heapq.heappush(
                    cola,
                    (
                        profundidad + 1,
                        _prioridad_url(destino),
                        len(encoladas),
                        destino,
                    ),
                )
                encoladas.add(destino)

    unicas: dict[tuple[str, str], Seccion] = {}
    for seccion in secciones:
        titulo = re.sub(r"\s+", " ", seccion.titulo).strip()
        if not titulo or not seccion.url:
            continue
        clave = (normalizar(titulo), seccion.url)
        unicas.setdefault(clave, seccion)
        if len(unicas) >= MAX_SECCIONES:
            break
    return tuple(unicas.values())


_CACHE_SECCIONES: dict[str, tuple[float, tuple[Seccion, ...]]] = {}
_TAREA_DESCUBRIMIENTO: asyncio.Task[tuple[Seccion, ...]] | None = None


def limpiar_cache_secciones() -> None:
    _CACHE_SECCIONES.clear()
    _ROBOTS.clear()
    global _TAREA_DESCUBRIMIENTO
    tarea = _TAREA_DESCUBRIMIENTO
    _TAREA_DESCUBRIMIENTO = None
    if tarea is not None and not tarea.done():
        tarea.cancel()


async def _descubrir_y_cachear(
    clave: str,
    dominios: tuple[str, ...],
    fetch: Callable[[str], Awaitable[str | None]] | None,
) -> tuple[Seccion, ...]:
    """Rastrea y guarda el índice; el trabajo no se pierde si nadie lo espera."""
    try:
        secciones = await descubrir_secciones(dominios, fetch=fetch)
    except Exception:
        secciones = secciones_semilla()
    _CACHE_SECCIONES[clave] = (time.monotonic(), secciones)
    return secciones


async def obtener_secciones(
    *, forzar: bool = False, fetch: Callable[[str], Awaitable[str | None]] | None = None
) -> tuple[Seccion, ...]:
    """Índice con TTL de ~6 h; si el crawl falla, quedan las semillas.

    Si el llamador se cansa de esperar (por ejemplo, se agotó su presupuesto de
    tiempo), el rastreo **continúa en segundo plano** y queda cacheado para las
    siguientes consultas; no se descarta el trabajo ya realizado.
    """
    from app.rag.web import _dominios_permitidos

    dominios = _dominios_permitidos()
    clave = ",".join(dominios)
    ahora = time.monotonic()
    guardado = _CACHE_SECCIONES.get(clave)
    if not forzar and guardado is not None and ahora - guardado[0] < TTL_SEGUNDOS:
        return guardado[1]

    global _TAREA_DESCUBRIMIENTO
    tarea = _TAREA_DESCUBRIMIENTO
    if forzar or tarea is None or tarea.done():
        tarea = asyncio.create_task(_descubrir_y_cachear(clave, dominios, fetch))
        _TAREA_DESCUBRIMIENTO = tarea
    try:
        return await asyncio.shield(tarea)
    except asyncio.CancelledError:
        raise
    except Exception:
        return secciones_semilla()
