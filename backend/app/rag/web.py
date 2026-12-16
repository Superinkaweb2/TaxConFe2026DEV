"""Recuperación web opcional, efímera y restringida a fuentes permitidas."""

from __future__ import annotations

import asyncio
import base64
import difflib
import html as html_lib
import ipaddress
import re
import socket
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit
from uuid import NAMESPACE_URL, uuid5

import httpx
import yaml

from app.core.config import REPO_ROOT, settings
from app.rag.cronograma import (
    es_consulta_cronograma_directa,
    es_consulta_vencimiento_omitido,
    responder_cronograma,
    responder_vencimiento_omitido,
)
from app.rag.discover import (
    UMBRAL_SECCION,
    Seccion,
    buscar_secciones,
    obtener_secciones,
    puntuar_seccion,
    secciones_semilla,
    tokens_significativos,
)
from app.rag.ingest import chunks_fallback
from app.rag.limpieza import limpiar_fragmento_web
from app.rag.normalizador import sinonimos_enlace
from app.rag.retrieve import Fragmento, Recuperacion, _seleccionar_para_contexto
from app.rag.tipocambio import (
    es_consulta_tipo_cambio,
    responder_tipo_cambio,
)
from app.rag.validate import normalizar
from scripts.importar_fuentes import ErrorContenido, extraer_texto_pdf, procesar_respuesta

SITIOS_PERMITIDOS_DEFAULT = REPO_ROOT / "corpus" / "sitios_permitidos.yaml"


def _ruta_sitios_permitidos() -> Path:
    configurada = settings.sitios_permitidos_path.strip()
    return Path(configurada) if configurada else SITIOS_PERMITIDOS_DEFAULT
MAX_PAGINA_BYTES = 10_000_000
MAX_PAGINAS = 3
PROFUNDIDAD_WEB = 1
USER_AGENT = "TaxConFe/1.0 (+RAG source retrieval; human review)"
# Los buscadores suelen rechazar identificadores de bot; el filtro de dominios
# permitidos se aplica después, sobre la URL real, no sobre el HTML del motor.
USER_AGENT_BUSQUEDA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

EXTENSIONES_NO_PAGINA = {
    ".css", ".js", ".mjs", ".map", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".svg", ".ico", ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".webm",
    ".zip", ".rar", ".7z", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
}
PARTES_EXCLUIDAS = ("javascript:", "mailto:", "tel:", "data:", "logout", "log-out", "salir")

PALABRAS_VACIAS = {
    "a",
    "al",
    "algo",
    "asi",
    "cada",
    "como",
    "con",
    "cuando",
    "de",
    "del",
    "dia",
    "el",
    "en",
    "es",
    "ese",
    "esta",
    "este",
    "la",
    "las",
    "le",
    "lo",
    "los",
    "me",
    "mi",
    "mis",
    "no",
    "o",
    "para",
    "por",
    "que",
    "se",
    "si",
    "su",
    "sus",
    "tengo",
    "tiene",
    "tienes",
    "un",
    "una",
    "uno",
    "unos",
    "y",
}


def _tokens(texto: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", normalizar(texto))
        if len(token) > 1 and token not in PALABRAS_VACIAS
    }


def _puntuar(pregunta: str, texto: str) -> float:
    pregunta_normalizada = normalizar(pregunta)
    texto_normalizado = normalizar(texto)
    pregunta_tokens = _tokens(pregunta)
    texto_tokens = _tokens(texto)
    puntuacion = float(len(pregunta_tokens & texto_tokens))

    # Consultas sobre vencimiento del RUC: ayudar a recuperar la fila correcta.
    if "ruc" in pregunta_normalizada:
        if "ruc" in texto_normalizado:
            puntuacion += 2
        if "4 y 5" in texto_normalizado and re.search(r"\b4\b", pregunta_normalizada):
            puntuacion += 4
    if "vencimiento" in texto_normalizado or "vencimientos" in texto_normalizado:
        puntuacion += 1
    if "cronograma" in texto_normalizado:
        puntuacion += 1
    return puntuacion


@lru_cache(maxsize=1)
def _dominios_permitidos() -> tuple[str, ...]:
    try:
        crudo = yaml.safe_load(_ruta_sitios_permitidos().read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return ()
    if isinstance(crudo, dict):
        dominios = crudo.get("dominios") or crudo.get("sitios_permitidos") or []
    elif isinstance(crudo, list):
        dominios = crudo
    else:
        return ()
    return tuple(
        dominio.strip().lower().removeprefix("www.").lstrip(".").rstrip(".")
        for dominio in dominios
        if isinstance(dominio, str) and dominio.strip()
    )


def _dominio_permitido(host: str, dominios: list[str] | tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".").removeprefix("www.")
    return any(host == dominio or host.endswith("." + dominio) for dominio in dominios)


def _ip_no_publica(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not ip.is_global


async def _dns_publico(host: str) -> bool:
    """Rechaza nombres que resuelven a IP privadas; reduce riesgo SSRF."""
    if _ip_no_publica(host):
        return False
    try:
        informacion = await asyncio.to_thread(
            socket.getaddrinfo, host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM
        )
    except OSError:
        return False
    if not informacion:
        return False
    for item in informacion:
        address = item[4][0]
        if _ip_no_publica(address):
            return False
    return True


def _url_permitida(url: str) -> bool:
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    if parsed.username or parsed.password:
        return False
    if parsed.port not in (None, 443):
        return False
    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return False
    if _ip_no_publica(host):
        return False
    if not _dominio_permitido(host, list(_dominios_permitidos())):
        return False
    return True


def _pregunta_cronograma(pregunta: str) -> bool:
    texto = normalizar(pregunta)
    if any(
        termino in texto
        for termino in ("cronograma", "calendario de vencimientos", "vencimientos mensuales")
    ):
        return True
    tema_vencimiento = any(
        termino in texto
        for termino in ("vencimiento", "vence", "vencimientos", "plazo", "declarar", "presentar")
    )
    tema_ruc = any(termino in texto for termino in ("ruc", "formulario virtual 621", "fv 621", "pdt 621", "621"))
    return tema_vencimiento and tema_ruc


def es_pregunta_temporal(pregunta: str) -> bool:
    """Detecta fechas, plazos o cronogramas que exigen el período vigente."""
    texto = normalizar(pregunta)
    return any(
        termino in texto
        for termino in (
            "cronograma",
            "calendario",
            "vencimiento",
            "vence",
            "vencimientos",
            "plazo",
            "plazos",
            "fecha",
            "fechas",
            "declarar",
            "declaracion",
            "presentar",
            "renta anual",
            "este mes",
            "este ano",
            "mes actual",
            "ano actual",
            "periodo",
            "periodo tributario",
        )
    )


def _anio_pregunta(pregunta: str, fecha_referencia: date) -> int:
    coincidencia = re.search(r"\b(20\d{2})\b", pregunta)
    return int(coincidencia.group(1)) if coincidencia else fecha_referencia.year


# --- Solicitudes de enlace y descubrimiento de secciones -----------------

UMBRAL_ENLACE_DIRECTO = 3.2
UMBRAL_ENLACE_BUSQUEDA = 2.5
# Margen para descubrir secciones de todos los dominios permitidos.
TIEMPO_MAXIMO_DESCUBRIMIENTO = 18.0
# Espera del índice de secciones dentro de la vía web (el rastreo sigue en
# segundo plano si se agota, y queda cacheado para la siguiente consulta).
TIEMPO_MAXIMO_INDICE_SECCIONES = 12.0

_PALABRAS_ENLACE = {
    "enlace", "enlaces", "link", "links", "url", "urls",
    "hipervinculo", "hipervinculos", "pagina", "paginas", "web", "webs",
} | set(sinonimos_enlace())
_FRASES_ENLACE = (
    "pagina web", "pagina oficial", "sitio web", "sitio oficial",
    "seccion del sitio", "seccion de la pagina", "seccion oficial",
    "seccion sobre", "seccion de", "apartado del sitio",
)
# Si la consulta pide explicación, plazo, norma o un trámite, no se responde
# solo con un enlace: sigue el flujo normal de recuperación.
_MOTIVOS_NO_ENLACE = (
    "que es", "que significa", "que son", "para que sirve", "explica",
    "explicar", "plazo", "vence", "vencimiento", "vencimientos", "declarar",
    "declaracion", "pagar", "pago", "norma", "ley", "articulo", "requisito",
    "requisitos", "como se", "como obtener", "como sacar", "como tramitar",
    "cuando", "cuanto", "calcular", "tengo que", "debo", "sancion", "multa",
    "tasa", "impuesto", "diferencia", "resumen",
    # El tipo de cambio se responde con el monto publicado, no con un enlace.
    "tipo de cambio", "tipos de cambio",
)
_MOTIVOS_NO_SECCION = _MOTIVOS_NO_ENLACE + (
    "cronograma", "calendario", "fecha", "fechas", "como", "que dia",
)


@dataclass(frozen=True)
class ResultadoEnlace:
    encontrado: bool
    url: str | None
    titulo: str
    cita_textual: str
    respuesta: str


def _menciona_enlace(texto: str) -> bool:
    """¿La consulta pide un enlace? Tolera errores de escritura y palabras pegadas.

    No se usa ninguna lista de palabras por idioma: se compara cada palabra
    de la consulta con las palabras de enlace por similitud de caracteres.
    """
    for token in tokens_significativos(texto):
        if token in _PALABRAS_ENLACE:
            return True
        if len(token) < 4:
            continue
        for palabra in _PALABRAS_ENLACE:
            if len(palabra) < 4:
                continue
            if difflib.SequenceMatcher(None, token, palabra).ratio() >= 0.78:
                return True
            # Palabra pegada: «linkdesunat» empieza por «link».
            if token.startswith(palabra) or token.endswith(palabra):
                return True
    return False


def es_solicitud_enlace(pregunta: str) -> str | None:
    """Devuelve el texto normalizado si la intención completa es pedir un enlace.

    Cubre dos casos: pedir explícitamente link/enlace/URL/sección (con o sin
    errores de escritura), o nombrar una sección conocida del menú oficial sin
    pedir explicación ni plazos. Las palabras sobrantes no estorban.
    """
    texto = normalizar(pregunta)
    if not texto:
        return None
    pide_explicacion = any(motivo in texto for motivo in _MOTIVOS_NO_ENLACE)
    menciona_enlace = _menciona_enlace(texto) or any(
        frase in texto for frase in _FRASES_ENLACE
    )
    if menciona_enlace:
        return None if pide_explicacion else texto

    if any(motivo in texto for motivo in _MOTIVOS_NO_SECCION):
        return None
    if len(texto.split()) > 16:
        return None
    if len({token for token in tokens_significativos(texto)}) < 2:
        return None
    # Sin pedir «link/enlace» explícitamente, la consulta debe nombrar una
    # sección con varias palabras («libro de reclamaciones»). Así una
    # pregunta de contenido que solo menciona un tema («RUC termina en 4»)
    # sigue el flujo normal y no se responde solo con un enlace.
    if buscar_secciones(
        texto,
        secciones_semilla(),
        maximo=1,
        umbral=UMBRAL_ENLACE_DIRECTO,
        minimo_palabras_descripcion=2,
    ):
        return texto
    return None


def _url_real_sin_ancla(url: str) -> str | None:
    """URL HTTPS permitida, sin ``#ancla`` ni credenciales.

    Algunos enlaces del propio portal de SUNAT siguen en ``http``; se
    normalizan a ``https`` solo cuando el host pertenece a un dominio
    permitido, sin cambiar el resto de la URL.
    """
    try:
        partes = urlsplit(url.strip())
    except ValueError:
        return None
    if partes.scheme not in {"https", "http"} or not partes.hostname:
        return None
    if partes.username or partes.password:
        return None
    if partes.port not in (None, 443, 80):
        return None
    limpia = urlunsplit(("https", partes.netloc, partes.path, partes.query, ""))
    return limpia if _url_permitida(limpia) else None


def _resultado_enlace_encontrado(url: str, titulo: str) -> ResultadoEnlace:
    limpia = _url_real_sin_ancla(url)
    if limpia is None:
        return _resultado_enlace_no_encontrado(titulo)
    titulo_limpio = re.sub(r"\s+", " ", titulo).strip() or limpia
    respuesta = (
        f"Encontré esta sección en un sitio oficial: «{titulo_limpio}».\n"
        f"{limpia}\n"
        "Fuente web · no verificada. Revisa la página antes de usarla."
    )
    return ResultadoEnlace(
        encontrado=True,
        url=limpia,
        titulo=titulo_limpio,
        cita_textual=f"Sección oficial: {titulo_limpio}.",
        respuesta=respuesta,
    )


def _resultado_enlace_no_encontrado(
    pregunta: str,
    sugerencias: list[tuple[float, Seccion]] | None = None,
) -> ResultadoEnlace:
    respuesta = (
        "No encontré ese enlace en los sitios oficiales permitidos (sunat.gob.pe, "
        f"gob.pe, mef.gob.pe) para «{pregunta.strip()}». "
        "No inventaré una URL; revisa el menú oficial o indica el nombre exacto "
        "de la sección."
    )
    if sugerencias:
        respuesta += "\nSecciones más parecidas:"
        for _puntuacion, seccion in sugerencias:
            respuesta += f"\n- {seccion.titulo}: {seccion.url}"
    return ResultadoEnlace(
        encontrado=False,
        url=None,
        titulo="Enlace no encontrado",
        cita_textual="",
        respuesta=respuesta,
    )


def _mejor_candidato_busqueda(
    objetivo: str, resultados: list[tuple[str, str]]
) -> ResultadoEnlace | None:
    mejor: tuple[float, str, str] | None = None
    for url, titulo in resultados:
        puntuacion = puntuar_seccion(objetivo, Seccion(titulo=titulo, url=url))
        if puntuacion < UMBRAL_ENLACE_BUSQUEDA:
            continue
        if mejor is None or puntuacion > mejor[0]:
            mejor = (puntuacion, url, titulo)
    if mejor is None:
        return None
    _puntuacion, url, titulo = mejor
    return _resultado_enlace_encontrado(url, titulo)


async def resolver_enlace(pregunta: str) -> ResultadoEnlace:
    """Resuelve un enlace real dentro de dominios permitidos, sin LLM.

    Orden: atajos sembrados del menú oficial, índice de secciones descubiertas
    (caché ~6 h, tiempo acotado), buscador de gob.pe y búsqueda restringida.
    """
    objetivo = normalizar(pregunta)
    for _puntuacion, seccion in buscar_secciones(
        objetivo, secciones_semilla(), maximo=3, umbral=UMBRAL_ENLACE_DIRECTO
    ):
        resultado = _resultado_enlace_encontrado(seccion.url, seccion.titulo)
        if resultado.encontrado:
            return resultado

    try:
        secciones = await asyncio.wait_for(
            obtener_secciones(), timeout=TIEMPO_MAXIMO_DESCUBRIMIENTO
        )
    except Exception:
        secciones = ()
    for _puntuacion, seccion in buscar_secciones(
        objetivo, secciones, maximo=3, umbral=UMBRAL_ENLACE_DIRECTO
    ):
        resultado = _resultado_enlace_encontrado(seccion.url, seccion.titulo)
        if resultado.encontrado:
            return resultado

    resultado = _mejor_candidato_busqueda(
        objetivo, await _resultados_gobpe(objetivo, 5)
    )
    if resultado is not None:
        return resultado

    proveedor = settings.web_search_provider.strip().lower()
    if proveedor not in {"none", "off", "gobpe"}:
        restringidos: list[tuple[str, str]] = []
        if settings.web_search_api_key.strip():
            restringidos.extend(await _resultados_brave(objetivo, 5))
        if not restringidos:
            restringidos.extend(await _resultados_bing(objetivo, 5))
        resultado = _mejor_candidato_busqueda(objetivo, restringidos)
        if resultado is not None:
            return resultado

    # Sin coincidencia suficiente: se responde de forma directa con las
    # secciones más parecidas, sin pasar por el RAG ni por el LLM.
    sugerencias = buscar_secciones(
        objetivo,
        tuple(secciones_semilla()) + tuple(secciones),
        maximo=3,
        umbral=0.0,
    )
    return _resultado_enlace_no_encontrado(pregunta, sugerencias)


def _recuperacion_enlace(resultado: ResultadoEnlace) -> Recuperacion:
    motivo = None if resultado.encontrado else "ENLACE_NO_ENCONTRADO"
    return Recuperacion(
        [],
        motivo_abstencion=motivo,
        respuesta_directa={
            "modo": "enlace",
            "respuesta": resultado.respuesta,
            "url": resultado.url,
            "titulo": resultado.titulo,
            "cita_textual": resultado.cita_textual,
            "abstencion": not resultado.encontrado,
            "motivo_abstencion": motivo,
        },
    )


def _recuperacion_cronograma(resultado) -> Recuperacion:
    return Recuperacion(
        [],
        motivo_abstencion=resultado.motivo_abstencion,
        respuesta_directa={
            "modo": "cronograma",
            "respuesta": resultado.respuesta,
            "url": resultado.url,
            "titulo": resultado.titulo,
            "cita_textual": resultado.cita_textual,
            "abstencion": resultado.abstencion,
            "motivo_abstencion": resultado.motivo_abstencion,
        },
    )


def _recuperacion_tipo_cambio(resultado) -> Recuperacion:
    return Recuperacion(
        [],
        motivo_abstencion=resultado.motivo_abstencion,
        respuesta_directa={
            "modo": "tipo_cambio",
            "respuesta": resultado.respuesta,
            "url": resultado.url,
            "titulo": resultado.titulo,
            "cita_textual": resultado.cita_textual,
            "abstencion": resultado.abstencion,
            "motivo_abstencion": resultado.motivo_abstencion,
        },
    )


def _resultados_registrados(pregunta: str, maximo: int) -> list[tuple[str, str]]:
    """Reutiliza enlaces ya incluidos por el gerente; no descubre internet gratis."""
    excel = REPO_ROOT / "docs" / "bateria_consultas_ff.xlsx"
    if not excel.is_file():
        return []
    try:
        # Importación perezosa: retrieval web sigue opcional y local sigue primero.
        from scripts.importar_fuentes import leer_fuentes

        filas = leer_fuentes(excel)
    except Exception:
        return []

    pregunta_tokens = _tokens(pregunta)
    relevante_cronograma = _pregunta_cronograma(pregunta)
    candidatas: list[tuple[float, str, str]] = []
    for fila in filas:
        if not _url_permitida(fila.url):
            continue
        parsed = urlsplit(fila.url)
        titulo = fila.titulo or parsed.hostname or fila.url
        fuente_tokens = _tokens(
            f"{titulo} {parsed.hostname or ''} {parsed.path.replace('_', ' ').replace('-', ' ')}"
        )
        puntuacion = float(len(pregunta_tokens & fuente_tokens))
        if relevante_cronograma:
            fuente_normalizada = normalizar(f"{titulo} {fila.url}")
            if any(
                termino in fuente_normalizada
                for termino in ("cronograma", "obligacion mensual", "vencimiento", "plazo")
            ):
                puntuacion += 5
            if "sunat" in fuente_normalizada:
                puntuacion += 1
            if "621" in fuente_normalizada:
                puntuacion += 1
        candidatas.append((puntuacion, fila.url, titulo))

    candidatas.sort(key=lambda item: (-item[0], item[1].lower()))
    con_relevancia = [item for item in candidatas if item[0] > 0]
    elegidas = (con_relevancia or candidatas)[:maximo]
    return [(url, titulo) for _puntuacion, url, titulo in elegidas]


def _fuentes_directas(pregunta: str, fecha_referencia: date) -> list[tuple[str, str]]:
    """URLs oficiales conocidas para trámites frecuentes y fechas vigentes."""
    fuentes: list[tuple[str, str]] = []
    pregunta_normalizada = normalizar(pregunta)
    anio = _anio_pregunta(pregunta, fecha_referencia)

    if "clave sol" in pregunta_normalizada:
        fuentes.extend(
            [
                (
                    "https://www.gob.pe/393-obtener-clave-sol",
                    "gob.pe - Obtener clave SOL",
                ),
                (
                    "https://orientacion.sunat.gob.pe/1088-clave-sol-obtencion-recuperacion",
                    "SUNAT - Clave SOL: obtención y recuperación",
                ),
            ]
        )

    if "ruc" in pregunta_normalizada and any(
        termino in pregunta_normalizada
        for termino in ("inscrib", "inscripcion", "que es", "persona natural")
    ):
        fuentes.append(
            (
                "https://www.gob.pe/284-inscripcion-en-el-ruc",
                "gob.pe - Inscripción en el RUC",
            )
        )

    if "renta" in pregunta_normalizada and any(
        termino in pregunta_normalizada
        for termino in ("anual", "declaracion jurada", "dj anual")
    ):
        # La URL del ejercicio consultado puede no existir todavía. Si no se
        # indicó un año, también se intenta el último ejercicio publicado; el
        # prompt obliga a distinguirlo del período vigente.
        ejercicios = [anio]
        if not re.search(r"\b20\d{2}\b", pregunta):
            ejercicios.append(anio - 1)
        for ejercicio in ejercicios:
            fuentes.append(
                (
                    "https://renta.sunat.gob.pe/personas/"
                    "cronograma-de-declaracion-renta-anual-"
                    f"{ejercicio}-formulario-ndeg-709",
                    f"SUNAT - Cronograma Renta Anual {ejercicio} (Formulario 709)",
                )
            )

    if any(
        termino in pregunta_normalizada
        for termino in ("mef", "ministerio de economia", "comunicado")
    ):
        comunicado = re.search(
            r"comunicado[^\d]{0,20}(\d{1,4})-(20\d{2})(?:-ef/50\.01)?",
            pregunta,
            re.I,
        )
        if comunicado:
            numero, anio_comunicado = comunicado.groups()
            fuentes.append(
                (
                    "https://www.mef.gob.pe/contenidos/presu_publ/comunicados/"
                    f"Comunicado_{numero.zfill(4)}_{anio_comunicado}EF5001.pdf",
                    f"MEF - Comunicado {numero.zfill(4)}-{anio_comunicado}-EF/50.01",
                )
            )
        fuentes.append(
            (
                "https://www.mef.gob.pe/es/comunicados-e-instructivos",
                "MEF - Comunicados e instructivos",
            )
        )

    if "igv" in pregunta_normalizada:
        fuentes.append(
            (
                "https://orientacion.sunat.gob.pe/igv-e-isc",
                "SUNAT - Orientación sobre IGV e ISC",
            )
        )

    if "sbs" in pregunta_normalizada:
        fuentes.append(
            (
                "https://www.gob.pe/sbs",
                "Superintendencia de Banca, Seguros y AFP - SBS",
            )
        )
    return fuentes


async def _resultados_brave(pregunta: str, maximo: int) -> list[tuple[str, str]]:
    """Búsqueda opcional con Brave; requiere API key y filtra dominios."""
    api_key = settings.web_search_api_key.strip()
    dominios = _dominios_permitidos()
    if not api_key or not dominios:
        return []
    filtro = " OR ".join(f"site:{dominio}" for dominio in dominios)

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            respuesta = await client.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": f"({filtro}) {pregunta}", "count": str(min(maximo, 20))},
                headers={"Accept": "application/json", "X-Subscription-Token": api_key},
            )
            respuesta.raise_for_status()
            datos = respuesta.json()
    except (httpx.HTTPError, ValueError, TypeError):
        return []

    resultados = datos.get("web", {}).get("results", []) if isinstance(datos, dict) else []
    encontrados: list[tuple[str, str]] = []
    if not isinstance(resultados, list):
        return []
    for resultado in resultados:
        if not isinstance(resultado, dict):
            continue
        url = resultado.get("url")
        titulo = resultado.get("title") or resultado.get("name") or ""
        if isinstance(url, str) and _url_permitida(url):
            encontrados.append((url, str(titulo)))
        if len(encontrados) >= maximo:
            break
    return encontrados


def _decodificar_enlace_bing(href: str) -> str:
    """Bing envuelve resultados en `/ck/a?...u=a1<base64>`."""
    try:
        consulta = parse_qs(urlsplit(href).query)
    except ValueError:
        return href
    destino = consulta.get("u", [""])[0]
    if not destino.startswith("a1"):
        return href
    crudo = destino[2:]
    crudo += "=" * (-len(crudo) % 4)
    try:
        return base64.urlsafe_b64decode(crudo).decode("utf-8", "replace")
    except (ValueError, TypeError):
        return href


async def _resultados_bing(pregunta: str, maximo: int) -> list[tuple[str, str]]:
    """Búsqueda HTML sin API key; filtra por los dominios oficiales permitidos."""
    dominios = _dominios_permitidos()
    if not dominios:
        return []
    # Todos los dominios permitidos entran en el filtro; el buscador los
    # restringe por «site:», no por una lista corta.
    filtro = " OR ".join(f"site:{dominio}" for dominio in dominios)
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            respuesta = await client.get(
                "https://www.bing.com/search",
                params={"q": f"({filtro}) {pregunta}", "setlang": "es", "count": "20"},
                headers={
                    "User-Agent": USER_AGENT_BUSQUEDA,
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "es-PE,es;q=0.9,en;q=0.5",
                },
            )
            respuesta.raise_for_status()
            cuerpo = respuesta.text
    except (httpx.HTTPError, ValueError, TypeError):
        return []

    encontrados: list[tuple[str, str]] = []
    vistas: set[str] = set()
    for bloque in re.findall(r'<li class="b_algo".*?</li>', cuerpo, re.S | re.I):
        coincidencia = re.search(
            r"<h2[^>]*>\s*<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>",
            bloque,
            re.S | re.I,
        )
        if not coincidencia:
            continue
        href = html_lib.unescape(coincidencia.group(1))
        url = _decodificar_enlace_bing(href)
        titulo = re.sub(r"<[^>]+>", " ", coincidencia.group(2))
        titulo = re.sub(r"\s+", " ", html_lib.unescape(titulo)).strip()
        if not _url_permitida(url) or url in vistas:
            continue
        vistas.add(url)
        encontrados.append((url, titulo or url))
        if len(encontrados) >= maximo:
            break
    return encontrados


async def _resultados_gobpe(pregunta: str, maximo: int) -> list[tuple[str, str]]:
    """Buscador JSON público de gob.pe; no requiere API key."""
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            respuesta = await client.get(
                "https://www.gob.pe/busquedas.json",
                params={"term": pregunta},
                headers={
                    "User-Agent": USER_AGENT_BUSQUEDA,
                    "Accept": "application/json",
                    "Accept-Language": "es-PE,es;q=0.9",
                },
            )
            respuesta.raise_for_status()
            datos = respuesta.json()
    except (httpx.HTTPError, ValueError, TypeError):
        return []

    atributos = (
        datos.get("data", {}).get("attributes", {})
        if isinstance(datos, dict)
        else {}
    )
    resultados = atributos.get("results", [])
    if not isinstance(resultados, list):
        return []

    encontrados: list[tuple[str, str]] = []
    vistas: set[str] = set()
    for resultado in resultados:
        if not isinstance(resultado, dict):
            continue
        crudo = resultado.get("url")
        if not isinstance(crudo, str):
            continue
        coincidencia = re.search(r"""href=['"]([^'"]+)""", crudo, re.I)
        href = html_lib.unescape(coincidencia.group(1)) if coincidencia else crudo
        url = urljoin("https://www.gob.pe/", href)
        url = url.split("#", 1)[0]
        if not _url_permitida(url) or url in vistas:
            continue
        vistas.add(url)
        titulo = (
            resultado.get("name_with_parent")
            or resultado.get("content_sub_title_card")
            or resultado.get("content")
            or url
        )
        titulo = re.sub(r"\s+", " ", str(titulo)).strip()
        encontrados.append((url, titulo or url))
        if len(encontrados) >= maximo:
            break
    return encontrados


async def _resultados_busqueda(pregunta: str, maximo: int) -> list[tuple[str, str]]:
    """Prioriza gob.pe; Brave/Bing son respaldos, nunca la vía automática inicial."""
    proveedor = settings.web_search_provider.strip().lower()
    if proveedor in {"none", "off"}:
        return []

    # Incluso una configuración antigua `bing` pasa por gob.pe primero. Así un
    # secret ya desplegado no convierte a Bing en el proveedor principal.
    encontrados = await _resultados_gobpe(pregunta, maximo)
    if not encontrados and settings.web_search_api_key.strip():
        encontrados.extend(await _resultados_brave(pregunta, maximo))
    if not encontrados and proveedor != "gobpe":
        encontrados.extend(await _resultados_bing(pregunta, maximo))

    vistos: set[str] = set()
    unicos: list[tuple[str, str]] = []
    for url, titulo in encontrados:
        if not _url_permitida(url) or url in vistos:
            continue
        vistos.add(url)
        unicos.append((url, titulo))
        if len(unicos) >= maximo:
            break
    return unicos


def _dominios_mencionados(pregunta: str) -> set[str]:
    """Dominios citados en la consulta, para priorizar sus secciones."""
    texto = normalizar(pregunta)
    mencionados: set[str] = set()
    if "sbs" in texto:
        mencionados.add("sbs.gob.pe")
    if "sunat" in texto:
        mencionados.add("sunat.gob.pe")
    if "mef" in texto:
        mencionados.add("mef.gob.pe")
    if "gob.pe" in texto or "gob pe" in texto:
        mencionados.add("gob.pe")
    return mencionados


def _prioridad_dominio(url: str, mencionados: set[str]) -> int:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    for dominio in mencionados:
        if host == dominio or host.endswith("." + dominio):
            return -1
    return 0


async def _resultados_secciones(
    pregunta: str, maximo: int
) -> list[tuple[str, str]]:
    """Secciones del índice descubierto que se parecen a la consulta.

    Las secciones del dominio que la consulta menciona van primero: el filtro
    de validez es el dominio, así que toda sección therein es consultable.
    """
    try:
        secciones = await asyncio.wait_for(
            obtener_secciones(), timeout=TIEMPO_MAXIMO_INDICE_SECCIONES
        )
    except Exception:
        return []
    mencionados = _dominios_mencionados(pregunta)
    coincidencias = buscar_secciones(
        pregunta, secciones, maximo=maximo, umbral=UMBRAL_SECCION
    )
    coincidencias.sort(key=lambda item: _prioridad_dominio(item[1].url, mencionados))
    return [(seccion.url, seccion.titulo) for _puntuacion, seccion in coincidencias]


async def _urls_candidatas(pregunta: str, fecha_referencia: date, maximo: int) -> list[tuple[str, str]]:
    """Orden de consulta: enlaces ya conocidos, secciones oficiales, búsqueda.

    Las secciones del dominio van antes que los buscadores: son las páginas
    oficiales del propio dominio y, por tanto, la fuente preferente.
    """
    candidatas = _fuentes_directas(pregunta, fecha_referencia)
    restantes = max(0, maximo - len(candidatas))
    if restantes:
        candidatas.extend(await _resultados_secciones(pregunta, restantes))
    restantes = max(0, maximo - len(candidatas))
    if restantes:
        candidatas.extend(await _resultados_busqueda(pregunta, restantes))
    restantes = max(0, maximo - len(candidatas))
    if restantes:
        candidatas.extend(_resultados_registrados(pregunta, restantes))

    vistas: set[str] = set()
    resultado: list[tuple[str, str]] = []
    for url, titulo in candidatas:
        if not _url_permitida(url) or url in vistas:
            continue
        vistas.add(url)
        resultado.append((url, titulo))
        if len(resultado) >= maximo:
            break
    return resultado


def _extraer_enlaces_html(html: str, url_base: str) -> list[str]:
    """Extrae href accesibles; no ejecuta JavaScript ni botones sin URL real."""
    enlaces: list[str] = []
    vistos: set[str] = set()
    for crudo in re.findall(r"""href\s*=\s*["']([^"']+)["']""", html, re.I):
        valor = crudo.strip()
        if not valor or valor.startswith("#"):
            continue
        valor_normalizado = valor.lower()
        if any(parte in valor_normalizado for parte in PARTES_EXCLUIDAS):
            continue
        try:
            url = urljoin(url_base, valor).split("#", 1)[0]
        except ValueError:
            continue
        if not _url_permitida(url):
            continue
        extension = Path(urlsplit(url).path.lower()).suffix
        if extension in EXTENSIONES_NO_PAGINA:
            continue
        if url in vistos:
            continue
        vistos.add(url)
        enlaces.append(url)
    return enlaces


def _extraer_texto(respuesta: httpx.Response, url: str, titulo: str) -> str:
    """Convierte HTML/PDF/texto permitido a texto; nunca aplica OCR."""
    extension, datos = procesar_respuesta(respuesta, url, titulo)
    if extension == ".md":
        texto = datos.decode("utf-8")
        prefijo = f"# {titulo}\n\n"
        if texto.startswith(prefijo):
            return texto[len(prefijo) :]
        return texto
    if extension == ".pdf":
        return extraer_texto_pdf(respuesta.content)
    raise ErrorContenido("tipo de contenido no soportado.")


async def _descargar_completo(url: str, titulo: str) -> tuple[str, list[str], str]:
    """Descarga HTML/PDF + enlaces; verifica redirección, SSRF y tamaño."""
    if not _url_permitida(url):
        raise ErrorContenido("URL no permitida.")

    url_actual = url
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.1",
        "Accept-Language": "es-PE,es;q=0.9,en;q=0.5",
    }
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=False, headers=headers) as client:
        for _redireccion in range(4):
            host = urlsplit(url_actual).hostname
            if not host or not await _dns_publico(host):
                raise ErrorContenido("Host no público.")
            respuesta = await client.get(url_actual)
            if respuesta.status_code in {301, 302, 303, 307, 308}:
                destino = respuesta.headers.get("location")
                if not destino:
                    raise ErrorContenido("Redirección sin destino.")
                url_actual = urljoin(url_actual, destino)
                # No seguir HTTP inseguro; algunos sitios oficiales redirigen
                # `http://` a su portada aunque el origen inicial sea HTTPS.
                if url_actual.lower().startswith("http://"):
                    url_actual = "https://" + url_actual[len("http://") :]
                if not _url_permitida(url_actual):
                    raise ErrorContenido("Redirección fuera de lista.")
                continue
            respuesta.raise_for_status()
            if len(respuesta.content) > MAX_PAGINA_BYTES:
                raise ErrorContenido("Página demasiado grande.")
            texto = _extraer_texto(respuesta, url_actual, titulo)
            tipo_contenido = (
                (respuesta.headers.get("content-type") or "").split(";")[0].strip().lower()
            )
            inicio = respuesta.content[:1024].lstrip().lower()
            es_html = (
                tipo_contenido in {"text/html", "application/xhtml+xml"}
                or inicio.startswith((b"<!doctype html", b"<html"))
            )
            enlaces = _extraer_enlaces_html(respuesta.text, url_actual) if es_html else []
            return texto, enlaces, url_actual
    raise ErrorContenido("Demasiadas redirecciones.")


async def _descargar(url: str, titulo: str) -> str:
    """Compatibilidad: descarga una página y devuelve texto."""
    texto, _enlaces, _url_final = await _descargar_completo(url, titulo)
    return texto


def _fragmentos_pagina(
    *, url: str, titulo: str, texto: str, pregunta: str, inicio_id: int
) -> list[Fragmento]:
    texto_limpio = limpiar_fragmento_web(texto)
    if not texto_limpio:
        return []
    fuente_id = uuid5(NAMESPACE_URL, url)
    fragmentos: list[Fragmento] = []
    for chunk in chunks_fallback(texto_limpio):
        texto_chunk = limpiar_fragmento_web(chunk.texto)
        if not texto_chunk:
            continue
        fragmentos.append(
            Fragmento(
                id=inicio_id + len(fragmentos),
                fragmento_id="",
                fuente_id=fuente_id,
                nivel=2,
                tipo="informe_sunat",
                titulo=titulo or urlsplit(url).hostname or url,
                numero=None,
                sigla=None,
                referencia=chunk.referencia,
                texto=texto_chunk,
                url_oficial=url,
                es_prueba=False,
                tema=None,
                postura=None,
                vigente_desde=None,
                vigente_hasta=None,
                score=_puntuar(pregunta, texto_chunk),
                similitud=None,
                coincidencia_lexica=True,
                origen="web",
            )
        )
    return fragmentos


async def resolver_directo_web(
    pregunta: str,
    fecha_referencia: date,
) -> Recuperacion | None:
    """Resuelve enlaces y cronogramas sin embeddings ni LLM.

    Devuelve ``None`` cuando la consulta no es de enlace ni de cronograma. Si
    la intención existe pero no hay coincidencia clara, devuelve la
    recuperación con ``respuesta_directa`` y abstención para que el servicio
    decida si sigue el flujo normal.
    """
    if not settings.web_retrieval_enabled:
        return None
    if es_consulta_tipo_cambio(pregunta):
        return _recuperacion_tipo_cambio(
            await responder_tipo_cambio(pregunta, fecha_referencia)
        )
    if es_consulta_vencimiento_omitido(pregunta):
        return _recuperacion_cronograma(
            await responder_vencimiento_omitido(pregunta, fecha_referencia)
        )
    if es_consulta_cronograma_directa(pregunta):
        return _recuperacion_cronograma(
            await responder_cronograma(pregunta, fecha_referencia)
        )
    if es_solicitud_enlace(pregunta) is not None:
        return _recuperacion_enlace(await resolver_enlace(pregunta))
    return None


async def recuperar_web(
    pregunta: str,
    fecha_referencia: date,
    maximo_paginas: int = MAX_PAGINAS,
    permitir_respuesta_directa: bool = True,
) -> Recuperacion:
    """Crawl web efímero acotado; no escribe DB ni marca verificación.

    ``permitir_respuesta_directa=False`` evita repetir la resolución de enlace
    o cronograma cuando el servicio ya la intentó antes de calcular embeddings.
    """
    if not settings.web_retrieval_enabled:
        return Recuperacion([], motivo_abstencion="SIN_FRAGMENTOS")

    if permitir_respuesta_directa:
        directa = await resolver_directo_web(pregunta, fecha_referencia)
        if directa is not None:
            return directa

    maximo = max(1, int(maximo_paginas))
    candidatas = await _urls_candidatas(pregunta, fecha_referencia, maximo)
    directas = {
        url: indice
        for indice, (url, _titulo) in enumerate(
            _fuentes_directas(pregunta, fecha_referencia)
        )
    }
    pendientes: list[tuple[float, str, str, int]] = [
        (
            _puntuar(pregunta, f"{titulo} {url}")
            + (1000 - directas[url] if url in directas else 0),
            url,
            titulo,
            0,
        )
        for url, titulo in candidatas
    ]
    procesadas: set[str] = set()
    encoladas: set[str] = {url for _score, url, _titulo, _depth in pendientes}
    fragmentos: list[Fragmento] = []
    siguiente_id = 1

    while pendientes and len(procesadas) < maximo:
        pendientes.sort(key=lambda item: (-item[0], item[1].lower()))
        _puntuacion, url, titulo, profundidad = pendientes.pop(0)
        if url in procesadas:
            continue
        procesadas.add(url)
        try:
            texto, enlaces, url_final = await _descargar_completo(url, titulo)
        except (httpx.HTTPError, ErrorContenido, OSError, ValueError, UnicodeEncodeError):
            continue

        if url_final in procesadas and url_final != url:
            continue
        procesadas.add(url_final)
        url_original = url_final or url
        nuevos = _fragmentos_pagina(
            url=url_original,
            titulo=titulo or urlsplit(url_original).hostname or url_original,
            texto=texto,
            pregunta=pregunta,
            inicio_id=siguiente_id,
        )
        siguiente_id += len(nuevos)
        fragmentos.extend(nuevos)

        if profundidad < PROFUNDIDAD_WEB:
            for enlace in enlaces:
                if not _url_permitida(enlace):
                    continue
                if enlace in procesadas or enlace in encoladas:
                    continue
                titulo_enlace = urlsplit(enlace).path.replace("_", " ").replace("-", " ")
                puntuacion = _puntuar(pregunta, f"{titulo_enlace} {enlace}")
                pendientes.append((puntuacion + 0.01, enlace, titulo_enlace or enlace, profundidad + 1))
                encoladas.add(enlace)

    if not fragmentos:
        return Recuperacion([], motivo_abstencion="SIN_FRAGMENTOS")

    relevantes = [fragmento for fragmento in fragmentos if fragmento.score > 0]
    candidatos = relevantes or fragmentos
    ordenados = sorted(candidatos, key=lambda item: (-item.score, item.id))
    mejores = ordenados[:8]
    seleccionados = _seleccionar_para_contexto(mejores, limite=8, max_por_fuente=4)
    return Recuperacion(seleccionados, conflicto=False, motivo_abstencion=None)
