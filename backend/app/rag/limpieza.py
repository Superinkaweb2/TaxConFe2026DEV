"""Limpieza determinista de navegación en textos web y corpus ya ingestado.

No interpreta ni reescribe contenido tributario: solo descarta bloques de
navegación reconocibles. Se usa antes del troceado web y, de forma acotada, al
preparar fragmentos antiguos del corpus para una consulta.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class _Unidad:
    texto: str
    es_item: bool = False


_MARCADORES_LISTA = {"-", "•", "*"}
_ETIQUETAS_NAVEGACION = {
    "pasar al contenido principal",
    "saltar al contenido principal",
    "saltar a contenido principal",
    "menu top",
    "main navigation",
    "navegacion principal",
    "menu principal",
    "toggle submenu",
    "buscar",
    "cerrar",
    "texto de busqueda en gob.pe",
    "texto de busqueda",
    "inicio - el estado - mef - sunat",
    "inicio - el estado",
    "el estado - mef - sunat",
}
_MARCADORES_LISTA_RE = re.compile(r"^\s*[-•*]\s+")
_ENLACE_MARKDOWN_RE = re.compile(r"\[[^\]]+\]\((?:https?://|/)[^)]+\)", re.I)
_URL_RE = re.compile(r"https?://[^\s)>]+", re.I)
_INICIO_CRONOGRAMA_MODAL_RE = re.compile(
    r"^cronograma\s+(?:x|×|�)\s+cerrar(?:\s+cronograma\b|\s*$)",
    re.I,
)


def _normalizar(texto: str) -> str:
    sin_tildes = "".join(
        caracter
        for caracter in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(caracter) != "Mn"
    )
    return re.sub(r"\s+", " ", sin_tildes).strip()


# Patrones de migas de pan (breadcrumbs) al inicio del texto
# Debe tener al menos 2-3 segmentos separados por delimitadores de navegación
_MIGAS_PAN_RE = re.compile(
    r"^(?:texto\s+de\s+busqueda\s+en\s+gob\.pe\s*[\-\>»]\s+)"
    r"(?:inicio\s*[\-\>»]\s+)"
    r"(?:el\s+estado\s*[\-\>»]\s+)"
    r"(?:mef\s*[\-\>»]\s+)"
    r"(?:sunat\s*[\-\>»]\s+)"
    r"(?:regimen\s+tributario\s*[\-\>»]\s+)?"
    r"(?:regimen\s+de\s+retenciones\s+del\s+igv\s*[\-\>»]\s*)?",
    re.I,
)


def empieza_con_boilerplate(texto: str) -> bool:
    """Reconoce los prefijos ya guardados por la extracción web anterior."""
    inicio = _normalizar(texto[:300])
    return (
        inicio.startswith(("pasar al contenido principal", "menu top"))
        or bool(_INICIO_CRONOGRAMA_MODAL_RE.match(inicio))
        or bool(_MIGAS_PAN_RE.match(inicio))
    )


def _en_unidades(texto: str) -> list[_Unidad]:
    """Separa párrafos y listas, incluidos los marcadores en su propio párrafo."""
    parrafos = [
        parrafo.strip()
        for parrafo in re.split(r"\n\s*\n", texto.replace("\r\n", "\n"))
        if parrafo.strip()
    ]
    unidades: list[_Unidad] = []
    indice = 0
    while indice < len(parrafos):
        parrafo = parrafos[indice]
        if parrafo in _MARCADORES_LISTA:
            if indice + 1 < len(parrafos):
                siguiente = parrafos[indice + 1]
                if siguiente not in _MARCADORES_LISTA:
                    unidades.append(_Unidad(siguiente, es_item=True))
                    indice += 2
                    continue
            indice += 1
            continue

        lineas = [linea.strip() for linea in parrafo.splitlines() if linea.strip()]
        if any(
            linea in _MARCADORES_LISTA or _MARCADORES_LISTA_RE.match(linea)
            for linea in lineas
        ):
            normales: list[str] = []
            marcador_pendiente = False
            for linea in lineas:
                if linea in _MARCADORES_LISTA:
                    if normales:
                        unidades.append(_Unidad("\n".join(normales)))
                        normales = []
                    marcador_pendiente = True
                    continue
                if marcador_pendiente:
                    unidades.append(_Unidad(linea, es_item=True))
                    marcador_pendiente = False
                    continue
                if _MARCADORES_LISTA_RE.match(linea):
                    if normales:
                        unidades.append(_Unidad("\n".join(normales)))
                        normales = []
                    item = _MARCADORES_LISTA_RE.sub("", linea, count=1).strip()
                    if item:
                        unidades.append(_Unidad(item, es_item=True))
                else:
                    normales.append(linea)
            if normales:
                unidades.append(_Unidad("\n".join(normales)))
        else:
            unidades.append(_Unidad(parrafo))
        indice += 1
    return unidades


def _item_navegacion(unidad: _Unidad) -> bool:
    if not unidad.es_item or not unidad.texto.strip():
        return False
    texto = unidad.texto.strip()
    # Las enumeraciones normativas suelen cerrar con puntuación; no se
    # descartan solo por ser una lista.
    return len(texto) <= 220 and not texto.endswith((".", ";", ":"))


def _pagina_con_muchos_menus(
    unidades: list[_Unidad], boilerplate: bool
) -> bool:
    if boilerplate:
        return True
    candidatos = [unidad for unidad in unidades if _item_navegacion(unidad)]
    if len(candidatos) < 3:
        return False
    caracteres_totales = sum(len(unidad.texto) for unidad in unidades)
    caracteres_items = sum(len(unidad.texto) for unidad in candidatos)
    return caracteres_items / max(1, caracteres_totales) >= 0.20


def _alta_densidad_enlaces(texto: str) -> bool:
    enlaces_md = list(_ENLACE_MARKDOWN_RE.finditer(texto))
    urls = list(_URL_RE.finditer(_ENLACE_MARKDOWN_RE.sub("", texto)))
    cantidad = len(enlaces_md) + len(urls)
    if cantidad >= 3:
        return True
    if cantidad < 2:
        return False
    caracteres_enlaces = sum(len(match.group(0)) for match in enlaces_md)
    caracteres_enlaces += sum(len(match.group(0)) for match in urls)
    return caracteres_enlaces / max(1, len(texto)) >= 0.35


def _inicia_cronograma_modal(unidades: list[_Unidad], indice: int) -> bool:
    normalizado = _normalizar(unidades[indice].texto)
    if _INICIO_CRONOGRAMA_MODAL_RE.match(normalizado):
        return True
    if normalizado != "cronograma":
        return False
    siguientes = [
        _normalizar(unidad.texto) for unidad in unidades[indice + 1 : indice + 7]
    ]
    hay_cierre = any(
        texto == "cerrar" or re.fullmatch(r"(?:x|×|�)\s+cerrar", texto)
        for texto in siguientes
    )
    return hay_cierre and any(
        texto.startswith("cronograma ") for texto in siguientes
    )


def _sin_navegacion(unidades: list[_Unidad], menu_pesado: bool) -> list[_Unidad]:
    conservadas: list[_Unidad] = []
    descartadas: list[bool] = []
    en_cronograma = False
    titulo_cronograma = False

    for indice, unidad in enumerate(unidades):
        normalizado = _normalizar(unidad.texto)
        if not en_cronograma and _inicia_cronograma_modal(unidades, indice):
            en_cronograma = True
            titulo_cronograma = bool(
                re.search(r"cerrar\s+cronograma\s+\S", normalizado)
            )
            conservadas.append(unidad)
            descartadas.append(True)
            continue
        if en_cronograma:
            if normalizado.startswith("cronograma "):
                titulo_cronograma = True
            if normalizado == "cerrar" and titulo_cronograma:
                en_cronograma = False
            conservadas.append(unidad)
            descartadas.append(True)
            continue
        if normalizado in {"footer menu", "pie de pagina"}:
            break

        descartar = normalizado in _ETIQUETAS_NAVEGACION
        descartar = descartar or _alta_densidad_enlaces(unidad.texto)
        descartar = descartar or (
            menu_pesado and _item_navegacion(unidad)
        )
        conservadas.append(unidad)
        descartadas.append(descartar)

    # Entre elementos de menú también hay títulos cortos de grupos de enlaces.
    # Solo se retiran cuando están rodeados por navegación ya descartada.
    for indice, unidad in enumerate(conservadas):
        if descartadas[indice] or unidad.es_item:
            continue
        texto = unidad.texto.strip()
        if not menu_pesado or len(texto) > 120 or texto.endswith((".", ";", ":")):
            continue
        antes = any(descartadas[max(0, indice - 2) : indice])
        despues = any(descartadas[indice + 1 : indice + 3])
        if antes and despues:
            descartadas[indice] = True

    return [
        unidad
        for indice, unidad in enumerate(conservadas)
        if not descartadas[indice]
    ]


def limpiar_texto_web(texto: str) -> str:
    """Elimina navegación y conserva los bloques de contenido restantes."""
    if not texto or not texto.strip():
        return ""
    unidades = _en_unidades(texto)
    menu_pesado = _pagina_con_muchos_menus(
        unidades, empieza_con_boilerplate(texto)
    )
    limpias = _sin_navegacion(unidades, menu_pesado)
    partes = [
        f"- {unidad.texto}" if unidad.es_item else unidad.texto
        for unidad in limpias
        if unidad.texto.strip()
    ]
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(partes)).strip()


def limpiar_fragmento_web(texto: str) -> str:
    """Devuelve vacío si tras la limpieza solo queda un resto de navegación."""
    limpio = limpiar_texto_web(texto)
    if not limpio:
        return ""
    unidades = _en_unidades(texto)
    menu_pesado = _pagina_con_muchos_menus(
        unidades, empieza_con_boilerplate(texto)
    )
    if menu_pesado and len(limpio) < 80 and len(limpio.split()) < 12:
        return ""
    return limpio
