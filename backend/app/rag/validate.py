"""Validación determinista de citas y referencias legales de la salida del LLM."""

import re
import unicodedata
from collections.abc import Iterable

from app.rag.retrieve import Fragmento

MARCADOR_RE = re.compile(r"\[(F\d+)\]")
REFERENCIAS_RE = re.compile(
    r"\b(articulo|art\.?|ley|d\.?\s*s\.?|decreto\s+legislativo|informe|rtf|resolucion)"
    r"\s+(?:n(?:ro|umero)?\.?\s*)?"
    r"([0-9]+[a-z]?(?:[-/][a-z0-9.-]+)*)",
    re.I,
)


def normalizar(texto: str) -> str:
    sin_tildes = "".join(
        caracter
        for caracter in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(caracter) != "Mn"
    )
    return re.sub(r"\s+", " ", sin_tildes).strip()


def _tipo_referencia(valor: str) -> str:
    compacto = re.sub(r"[.\s]", "", valor).lower()
    if compacto in {"articulo", "art"}:
        return "articulo"
    if compacto == "ds":
        return "ds"
    return compacto


def referencias_legales(texto: str) -> set[tuple[str, str]]:
    normalizado = normalizar(texto)
    return {
        (_tipo_referencia(coincidencia.group(1)), coincidencia.group(2).rstrip("."))
        for coincidencia in REFERENCIAS_RE.finditer(normalizado)
    }


def _referencias_contexto(fragmentos: Iterable[Fragmento]) -> set[tuple[str, str]]:
    referencias: set[tuple[str, str]] = set()
    for fragmento in fragmentos:
        texto = " ".join(
            parte or ""
            for parte in (fragmento.texto, fragmento.numero, fragmento.referencia)
        )
        referencias.update(referencias_legales(texto))
    return referencias


def validar_respuesta(
    salida: dict,
    fragmentos: list[Fragmento],
    conflicto_detectado: bool = False,
) -> list[str]:
    """Devuelve todos los motivos de invalidación; una lista vacía es válida."""
    errores: list[str] = []
    if not isinstance(salida, dict):
        return ["La salida no es un objeto JSON."]
    respuesta = salida.get("respuesta")
    citas = salida.get("citas")
    conflicto = salida.get("conflicto")
    sin_evidencia = salida.get("sin_evidencia")
    if not isinstance(respuesta, str) or not respuesta.strip():
        errores.append("respuesta debe ser texto no vacío.")
        respuesta = "" if not isinstance(respuesta, str) else respuesta
    if not isinstance(citas, list):
        errores.append("citas debe ser una lista.")
        citas = []
    if type(conflicto) is not bool:
        errores.append("conflicto debe ser booleano.")
        conflicto = False
    if type(sin_evidencia) is not bool:
        errores.append("sin_evidencia debe ser booleano.")
        sin_evidencia = False

    por_id = {fragmento.fragmento_id: fragmento for fragmento in fragmentos}
    fuentes_citadas: set[str] = set()
    posturas_citadas: set[str] = set()
    for indice, cita in enumerate(citas, 1):
        if not isinstance(cita, dict):
            errores.append(f"La cita {indice} no es un objeto.")
            continue
        fragmento_id = cita.get("fragmento_id")
        cita_textual = cita.get("cita_textual")
        fragmento = por_id.get(fragmento_id)
        if fragmento is None:
            errores.append(f"La cita {indice} usa un fragmento_id inexistente: {fragmento_id}.")
            continue
        if not isinstance(cita_textual, str):
            errores.append(f"La cita {indice} no tiene cita_textual válida.")
            continue
        normalizada = normalizar(cita_textual)
        if len(normalizada) < 20:
            errores.append(f"La cita {indice} tiene menos de 20 caracteres normalizados.")
        elif normalizada not in normalizar(fragmento.texto):
            errores.append(f"La cita {indice} no es subcadena de {fragmento_id}.")
        fuentes_citadas.add(str(fragmento.fuente_id))
        if fragmento.postura:
            posturas_citadas.add(fragmento.postura)

    if not sin_evidencia and not citas:
        errores.append("Una respuesta con sin_evidencia=false necesita al menos una cita.")
    for marcador in MARCADOR_RE.findall(respuesta):
        if marcador not in por_id:
            errores.append(f"El marcador [{marcador}] no existe en el contexto.")

    permitidas = _referencias_contexto(fragmentos)
    inventadas = sorted(referencias_legales(respuesta) - permitidas)
    if inventadas:
        errores.append(
            "Referencias legales ausentes de los fragmentos: "
            + ", ".join(f"{tipo} {numero}" for tipo, numero in inventadas)
            + "."
        )

    if (conflicto or conflicto_detectado) and not sin_evidencia:
        if len(fuentes_citadas) < 2:
            errores.append("Un conflicto requiere citas de al menos dos fuentes distintas.")
        if conflicto_detectado and len(posturas_citadas) < 2:
            errores.append("El conflicto debe mostrar las dos posturas detectadas.")
    return errores
