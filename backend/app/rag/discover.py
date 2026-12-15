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
MAX_ENLACES_POR_PAGINA = 60
# Portadas encoladas para el descubrimiento: una por dominio permitido.
MAX_ENTRADAS = 12
MAX_SECCIONES = 400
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
TITULOS_GENERICOS = {
    "inicio", "leer mas", "ver mas", "ver todos", "ver todas", "conocer mas",
    "ir", "click aqui", "aqui", "menu", "cerrar", "compartir",
}

# Atajos sembrados leyendo el menú real de SUNAT/gob.pe. No sustituyen al
# descubrimiento: son solo la primera comprobación barata y estable.
SECCIONES_CONOCIDAS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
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

_PALABRAS_IGNORADAS = {
    "a", "al", "algo", "asi", "cada", "como", "con", "cuando", "de", "del",
    "dia", "el", "en", "es", "esa", "ese", "esta", "este", "la", "las", "le",
    "lo", "los", "me", "mi", "mis", "no", "o", "para", "por", "que", "se",
    "si", "su", "sus", "un", "una", "uno", "unos", "y", "dame", "muestrame",
    "muestrame", "donde", "cual", "cuales", "quiero", "necesito", "busco",
    "enlace", "enlaces", "link", "links", "url", "urls", "hipervinculo",
    "hipervinculos", "seccion", "secciones", "sitio", "web", "pagina",
    "paginas", "sobre", "sunat", "gob", "pe", "mef", "www", "http", "https",
}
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
    titulo: str
    url: str
    nivel: int = 0
    origen: str = "descubierta"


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


def _tokens_relevantes(texto: str) -> set[str]:
    tokens = {
        token
        for token in re.findall(r"[a-z0-9]+", normalizar(texto))
        if len(token) > 2 and token not in _PALABRAS_IGNORADAS
    }
    ampliados = set(tokens)
    for token in tokens:
        ampliados.update(_ALIAS.get(token, set()))
    return ampliados


def tokens_relevantes(texto: str) -> set[str]:
    """Tokens normalizados (sin vacías) más alias de dominio."""
    return _tokens_relevantes(texto)


def puntuar_seccion(consulta: str, seccion: Seccion) -> float:
    """Similitud determinista sobre el título; nunca consulta al LLM.

    Se usa solo el título visible de la sección: la ruta suele compartir
    palabras genéricas (``contactenos``, ``institucional``) que provocarían
    falsos positivos entre secciones distintas.
    """
    consulta_tokens = _tokens_relevantes(consulta)
    seccion_tokens = _tokens_relevantes(seccion.titulo)
    if not consulta_tokens or not seccion_tokens:
        return 0.0

    comunes = consulta_tokens & seccion_tokens
    if not comunes:
        ratio = difflib.SequenceMatcher(
            None, " ".join(sorted(consulta_tokens)), " ".join(sorted(seccion_tokens))
        ).ratio()
        return ratio if ratio >= 0.75 else 0.0

    cobertura_consulta = len(comunes) / len(consulta_tokens)
    cobertura_seccion = len(comunes) / len(seccion_tokens)
    ratio = difflib.SequenceMatcher(
        None, " ".join(sorted(consulta_tokens)), " ".join(sorted(seccion_tokens))
    ).ratio()
    bonus = 2.0 if consulta_tokens <= seccion_tokens else 0.0
    return 2.5 * cobertura_consulta + cobertura_seccion + ratio + bonus


def buscar_secciones(
    consulta: str,
    secciones: tuple[Seccion, ...] | list[Seccion] | None = None,
    *,
    maximo: int = 5,
    umbral: float = UMBRAL_SECCION,
) -> list[tuple[float, Seccion]]:
    """Ordena secciones por similitud; devuelve solo coincidencias claras."""
    candidatas = tuple(secciones) if secciones is not None else secciones_semilla()
    puntuadas = [
        (puntuar_seccion(consulta, seccion), seccion) for seccion in candidatas
    ]
    claras = [item for item in puntuadas if item[0] >= umbral]
    claras.sort(key=lambda item: (-item[0], item[1].titulo.lower(), item[1].url))
    return claras[:maximo]


def secciones_semilla() -> tuple[Seccion, ...]:
    return tuple(
        Seccion(titulo=titulo, url=url, nivel=0, origen="semilla")
        for titulo, url, _alias in SECCIONES_CONOCIDAS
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
    """
    entradas: list[str] = []
    for dominio in dominios:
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


async def descubrir_secciones(
    dominios: tuple[str, ...] | None = None,
    *,
    max_paginas: int = MAX_PAGINAS,
    max_profundidad: int = MAX_PROFUNDIDAD,
    fetch: Callable[[str], Awaitable[str | None]] | None = None,
) -> tuple[Seccion, ...]:
    """Crawl acotado de portadas/menús; devuelve un índice de secciones."""
    if dominios is None:
        from app.rag.web import _dominios_permitidos

        dominios = _dominios_permitidos()
    dominios = tuple(dict.fromkeys(d.lower().removeprefix("www.") for d in dominios))
    if not dominios:
        return secciones_semilla()
    fetch = fetch or _fetch_html

    secciones: list[Seccion] = list(secciones_semilla())
    procesadas: set[str] = set()
    encoladas: set[str] = set()
    cola: list[tuple[int, int, str]] = []
    for indice, url in enumerate(_entradas(dominios)):
        if url not in encoladas:
            heapq.heappush(cola, (0, _prioridad_url(url), url))
            encoladas.add(url)
        if indice >= MAX_ENTRADAS:
            break

    while cola and len(procesadas) < max(1, max_paginas):
        profundidad, _prioridad, url = heapq.heappop(cola)
        if url in procesadas:
            continue
        procesadas.add(url)
        if not await _robots_permite(url):
            continue
        html = await fetch(url)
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
            heapq.heappush(cola, (profundidad + 1, _prioridad_url(destino), destino))
            encoladas.add(destino)
        await asyncio.sleep(0)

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


def limpiar_cache_secciones() -> None:
    _CACHE_SECCIONES.clear()
    _ROBOTS.clear()


async def obtener_secciones(
    *, forzar: bool = False, fetch: Callable[[str], Awaitable[str | None]] | None = None
) -> tuple[Seccion, ...]:
    """Índice con TTL de ~6 h; si el crawl falla, quedan las semillas."""
    from app.rag.web import _dominios_permitidos

    dominios = _dominios_permitidos()
    clave = ",".join(dominios)
    ahora = time.monotonic()
    guardado = _CACHE_SECCIONES.get(clave)
    if not forzar and guardado is not None and ahora - guardado[0] < TTL_SEGUNDOS:
        return guardado[1]
    try:
        secciones = await descubrir_secciones(dominios, fetch=fetch)
    except Exception:
        secciones = secciones_semilla()
    _CACHE_SECCIONES[clave] = (ahora, secciones)
    return secciones
