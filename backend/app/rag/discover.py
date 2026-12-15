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
# Palabras de ruta sin valor temático: no deben rigir la similitud.
TOKENS_RUTA_GENERICOS = {
    "www", "http", "https", "index", "html", "htm", "php", "aspx", "asp",
    "es", "en", "pagina", "institucional", "default", "home", "principal",
    "pdf", "file", "upload", "document", "docs", "pe", "gob", "sunat", "sbs",
    "mef", "congreso", "elperuano", "comunidadandina",
}
# Nombres de dominio: no describen el tema de una sección.
TOKENS_DOMINIO = {
    "sunat", "gob", "pe", "mef", "sbs", "congreso", "elperuano",
    "comunidadandina",
}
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


def _tokens_comparables(texto: str) -> set[str]:
    """Tokens canónicos para comparar consulta y sección."""
    return {_canonical(token) for token in _tokens_relevantes(texto)}


def _tokens_ruta(url: str) -> set[str]:
    """Tokens con significado de la ruta de la sección.

    La ruta aporta el tema (``/directorio-de-empresas-supervisadas/``), pero
    trae palabras genéricas y el nombre del dominio, que no deben confundir la
    similitud; por eso se descartan.
    """
    tokens: set[str] = set()
    for parte in urlsplit(url).path.split("/"):
        for token in re.findall(r"[a-z0-9]+", normalizar(parte)):
            if len(token) <= 2 or token.isdigit():
                continue
            if token in TOKENS_RUTA_GENERICOS:
                continue
            tokens.add(_canonical(token))
    return tokens


def _mejor_fraccion(consulta_tokens: set[str], seccion_tokens: set[str]) -> float:
    """Fracción mejor cubierta de la consulta por la sección.

    Una consulta larga («tasas de interés SBS depósitos y créditos») no la
    cubre ninguna página completa; lo pertinente es su **núcleo** (las dos
    palabras que identifican el tema). Se mide el mejor par de la consulta que
    aparece en la sección, de forma determinista y sin LLM.
    """
    if not consulta_tokens:
        return 0.0
    if len(consulta_tokens) == 1:
        return 1.0 if consulta_tokens & seccion_tokens else 0.0
    mejor = 0.0
    for a in consulta_tokens:
        for b in consulta_tokens:
            if a >= b:
                continue
            comunes = len({a, b} & seccion_tokens)
            if comunes:
                mejor = max(mejor, comunes / 2)
    return mejor


def puntuar_seccion(consulta: str, seccion: Seccion) -> float:
    """Similitud determinista sobre el título y la ruta; nunca consulta al LLM.

    Se combinan los tokens del **título visible** con los de la **ruta** de la
    sección, descartando de esta las palabras genéricas (``index``, ``institucional``…)
    y el nombre del dominio: así ``tasas de interés SBS`` encuentra la sección
    ``/estadisticas/tasa-de-interes/tasas-de-interes-promedio`` aunque el menú
    solo diga «Promedio». El umbral de similitud no se modifica y se exige que
    la consulta y la sección compartan al menos dos palabras (una si la
    consulta es de una sola palabra) para no devolver secciones por un único
    término genérico.
    """
    consulta_tokens = {
        token
        for token in _tokens_comparables(consulta)
        if token not in TOKENS_DOMINIO
    }
    seccion_tokens = _tokens_comparables(seccion.titulo) | _tokens_ruta(seccion.url)
    if not consulta_tokens or not seccion_tokens:
        return 0.0

    comunes = consulta_tokens & seccion_tokens
    minimo = 1 if len(consulta_tokens) == 1 else 2
    if len(comunes) < minimo:
        # Una sola palabra en común no identifica una sección: se descarta.
        return 0.0

    fraccion = _mejor_fraccion(consulta_tokens, seccion_tokens)
    cobertura_consulta = len(comunes) / len(consulta_tokens)
    cobertura_seccion = len(comunes) / len(seccion_tokens)
    ratio = difflib.SequenceMatcher(
        None, " ".join(sorted(consulta_tokens)), " ".join(sorted(seccion_tokens))
    ).ratio()
    bonus = 2.0 if consulta_tokens <= seccion_tokens else 0.0
    return 2.5 * fraccion + 0.5 * cobertura_consulta + cobertura_seccion + ratio + bonus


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
