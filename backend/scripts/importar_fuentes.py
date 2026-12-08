#!/usr/bin/env python3
"""Importa fuentes desde el Excel del gerente y crea metadatos sin verificar.

La descarga solo se permite desde los dominios de `corpus/sitios_permitidos.yaml`.
No ingesta documentos ni escribe en la base de datos. `verificado: true` únicamente
se pone en `--confirmar-lote` después de que una persona escriba `CONFIRMO`.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
import openpyxl
import yaml
from pypdf import PdfReader

RAIZ_REPO = Path(__file__).resolve().parents[2]
EXCEL_POR_DEFECTO = RAIZ_REPO / "docs/bateria_consultas_ff.xlsx"
SITIOS_POR_DEFECTO = RAIZ_REPO / "corpus/sitios_permitidos.yaml"
CORPUS_POR_DEFECTO = RAIZ_REPO / "corpus/oficial"
REPORTE_POR_DEFECTO = RAIZ_REPO / "logs/importar_fuentes.txt"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
ACCEPT_NAVEGADOR = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "image/avif,image/webp,image/apng,*/*;q=0.8"
)
ACCEPT_LANGUAGE = "es-PE,es;q=0.9,en;q=0.8"
TIMEOUT_NAVEGADOR_MS = 60_000
INSTALACION_PLAYWRIGHT = (
    "Playwright no está instalado. Desde backend, instala la dependencia opcional "
    "con: python -m pip install -e \".[fuentes]\". No descargues navegadores: "
    "el importador usa el Edge instalado (channel=msedge)."
)

VALOR_PENDIENTE = "PENDIENTE"
VALOR_COMPLETAR = "COMPLETAR"
TIPOS_FUENTE = {
    "norma",
    "informe_sunat",
    "oficio",
    "rtf_observancia",
    "rtf",
    "casacion",
    "boletin",
}
CAMPOS_OBLIGATORIOS = ("nivel", "tipo", "titulo")
CAMPOS_OPCIONALES = (
    "url_oficial",
    "archivo",
    "numero",
    "emisor",
    "sigla",
    "fecha_publicacion",
    "vigente_desde",
    "vigente_hasta",
    "tema",
    "postura",
)
ORDEN_CAMPOS = [
    "nivel",
    "tipo",
    "titulo",
    "url_oficial",
    "archivo",
    "numero",
    "emisor",
    "sigla",
    "fecha_publicacion",
    "vigente_desde",
    "vigente_hasta",
    "tema",
    "postura",
    "nota",
]

RE_INFORME = re.compile(
    r"\bInformes?\s+(?:N(?:[.°º]|ro\.?)?\s*)?"
    r"\d{1,6}(?:\s+y\s+\d{1,6})?[-/]\d{4}[-/]SUNAT(?:[/-][0-9A-Z.]{4,12})?",
    re.IGNORECASE,
)
RE_OFICIO = re.compile(
    r"\bOficios?\s+(?:N(?:[.°º]|ro\.?)?\s*)?"
    r"\d{1,6}(?:\s+y\s+\d{1,6})?[-/]\d{4}[-/]EF(?:[/-][0-9A-Z.]{4,12})?",
    re.IGNORECASE,
)
RE_RS = re.compile(r"\bRS\s+(\d{1,6}-\d{4}/SUNAT)\b", re.IGNORECASE)
RE_DS = re.compile(r"\bD\.S\.\s+(\d{1,6}-\d{4}-EF)\b", re.IGNORECASE)
RE_DLEG = re.compile(r"\bD\.Leg\.\s+(\d{1,6})\b", re.IGNORECASE)
RE_DLEG_LARGO = re.compile(r"\bDecreto\s+Legislativo\s+(\d{1,6})\b", re.IGNORECASE)
RE_DECISION = re.compile(r"\bDecisi[oó]n\s+(\d{1,4})\b", re.IGNORECASE)
RE_FECHA_NUM = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")
RE_FECHA_TEXTO = re.compile(
    r"\b(\d{1,2})\s+de\s+([a-záéíóúü]+)\s+de\s+(\d{4})\b", re.IGNORECASE
)
MESES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}
RESERVADOS_WINDOWS = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


class ErrorImportacion(Exception):
    """Error controlado que no debe tumbar el resto del lote."""


class ErrorContenido(ErrorImportacion):
    """La respuesta no es un PDF con texto ni una página con texto."""


@dataclass
class FilaExcel:
    fila: int
    titulo: str
    url: str


@dataclass
class Fuente:
    fila: int
    titulo: str
    url: str
    clave: str
    host: str
    permitida: bool
    metadata: dict[str, Any] = field(default_factory=dict)
    pendientes: list[str] = field(default_factory=list)


@dataclass
class Resultado:
    estado: str
    titulo: str
    url: str
    motivo: str = ""
    archivo: str = ""
    nivel: Any = ""
    tipo: str = ""
    numero: str = ""
    pendientes: list[str] = field(default_factory=list)


@dataclass
class ContenidoNavegador:
    extension: str
    datos: bytes
    url_final: str


@dataclass
class Reporte:
    modo: str
    excel: Path
    todos: list[Resultado] = field(default_factory=list)
    descargados: list[Resultado] = field(default_factory=list)
    duplicados: list[Resultado] = field(default_factory=list)
    fuera_lista: list[Resultado] = field(default_factory=list)
    fallidos: list[Resultado] = field(default_factory=list)
    listos: list[Resultado] = field(default_factory=list)
    completos: list[Resultado] = field(default_factory=list)
    pendientes: list[Resultado] = field(default_factory=list)
    fichas: list[Resultado] = field(default_factory=list)


class Limitador:
    """Mantiene al menos `intervalo` segundos entre peticiones."""

    def __init__(
        self,
        intervalo: float = 1.0,
        reloj: Callable[[], float] = time.monotonic,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self.intervalo = max(0.0, intervalo)
        self._reloj = reloj
        self._dormir = dormir
        self._ultimo: float | None = None

    def esperar(self) -> None:
        ahora = self._reloj()
        if self._ultimo is not None:
            pausa = self.intervalo - (ahora - self._ultimo)
            if pausa > 0:
                self._dormir(pausa)
        self._ultimo = self._reloj()


def _sin_acentos(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in normalizado if not unicodedata.combining(c))


def _normalizar_espacios(texto: str) -> str:
    return re.sub(r"\s+", " ", texto).strip()


def normalizar_url(bruta: str) -> str | None:
    """Devuelve una URL http(s) canónica o None si no es válida."""
    texto = (bruta or "").strip()
    if not texto:
        return None
    if "://" not in texto:
        texto = "https://" + texto
    try:
        partes = urlsplit(texto)
        puerto = partes.port
    except ValueError:
        return None
    esquema = partes.scheme.lower()
    if esquema not in {"http", "https"}:
        return None
    if partes.username or partes.password:
        return None
    host = (partes.hostname or "").lower().rstrip(".")
    if not host or " " in host:
        return None
    netloc = host
    if puerto and not (
        (esquema == "http" and puerto == 80)
        or (esquema == "https" and puerto == 443)
    ):
        netloc = f"{host}:{puerto}"
    ruta = quote(partes.path or "/", safe="/:@!$&'()*+,;=-._~%")
    if len(ruta) > 1:
        ruta = ruta.rstrip("/") or "/"
    consulta = quote(partes.query, safe="=&?/:@!$'()*+,;-._~%")
    return urlunsplit((esquema, netloc, ruta, consulta, ""))


def clave_url(url: str) -> str:
    """Clave de deduplicación: sin www., sin puerto por defecto ni barra final."""
    partes = urlsplit(url)
    host = (partes.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    try:
        puerto = partes.port
    except ValueError:
        puerto = None
    netloc = host
    if puerto and not (
        (partes.scheme.lower() == "http" and puerto == 80)
        or (partes.scheme.lower() == "https" and puerto == 443)
    ):
        netloc = f"{host}:{puerto}"
    ruta = partes.path or "/"
    if len(ruta) > 1:
        ruta = ruta.rstrip("/") or "/"
    return urlunsplit((partes.scheme.lower(), netloc, ruta, partes.query, ""))


def dominio_permitido(host: str, dominios: list[str]) -> bool:
    host = (host or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return any(host == d or host.endswith("." + d) for d in dominios)


def cargar_dominios(ruta: Path) -> list[str]:
    if not ruta.is_file():
        raise ErrorImportacion(f"No existe el archivo de sitios permitidos: {ruta}")
    try:
        datos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ErrorImportacion(f"No se pudo leer {ruta}: {exc}") from exc
    if isinstance(datos, dict):
        crudos = datos.get("dominios") or datos.get("sitios_permitidos") or []
    elif isinstance(datos, list):
        crudos = datos
    else:
        raise ErrorImportacion("El archivo de sitios permitidos debe ser una lista o un objeto con 'dominios'.")
    dominios: list[str] = []
    for crudo in crudos:
        if not isinstance(crudo, str) or not crudo.strip():
            raise ErrorImportacion("Hay un dominio vacío o inválido en sitios_permitidos.yaml.")
        dominio = crudo.strip().lower().removeprefix("www.").lstrip(".").rstrip(".")
        if not dominio:
            raise ErrorImportacion("Hay un dominio vacío o inválido en sitios_permitidos.yaml.")
        dominios.append(dominio)
    if not dominios:
        raise ErrorImportacion("sitios_permitidos.yaml no contiene dominios.")
    return dominios


def _normalizar_encabezado(valor: Any) -> str:
    return _sin_acentos(str(valor or "")).strip().casefold()


def _texto_celda(celda: Any) -> str:
    valor = celda.value
    if valor is None:
        return ""
    if isinstance(valor, str):
        return valor.strip()
    return str(valor).strip()


def leer_fuentes(excel: Path) -> list[FilaExcel]:
    if not excel.is_file():
        raise ErrorImportacion(f"No existe el Excel: {excel}")
    try:
        libro = openpyxl.load_workbook(excel, data_only=True)
    except Exception as exc:
        raise ErrorImportacion(f"No se pudo abrir el Excel {excel}: {exc}") from exc
    try:
        hoja = None
        for nombre in libro.sheetnames:
            if _normalizar_encabezado(nombre) == "fuentes":
                hoja = libro[nombre]
                break
        if hoja is None:
            raise ErrorImportacion("El Excel no tiene una hoja llamada 'Fuentes'.")

        filas = hoja.iter_rows()
        cabecera: int | None = None
        col_titulo: int | None = None
        col_url: int | None = None
        for numero, fila in enumerate(filas, start=1):
            valores = [_normalizar_encabezado(c.value) for c in fila]
            for indice, valor in enumerate(valores):
                if valor in {"fuente", "titulo"} and col_titulo is None:
                    col_titulo = indice
                if valor in {"enlace", "url", "link"} and col_url is None:
                    col_url = indice
            if col_titulo is not None and col_url is not None:
                cabecera = numero
                break
            if numero >= 10:
                break
        if cabecera is None or col_titulo is None or col_url is None:
            raise ErrorImportacion("La hoja 'Fuentes' no tiene las columnas 'Fuente' y 'Enlace'.")

        resultados: list[FilaExcel] = []
        for desplazamiento, fila in enumerate(filas, start=1):
            celda_titulo = fila[col_titulo] if col_titulo < len(fila) else None
            celda_url = fila[col_url] if col_url < len(fila) else None
            titulo = _texto_celda(celda_titulo) if celda_titulo is not None else ""
            url = _texto_celda(celda_url) if celda_url is not None else ""
            if celda_url is not None and celda_url.hyperlink is not None:
                destino = celda_url.hyperlink.target
                if destino and not url.lower().startswith(("http://", "https://")):
                    url = destino.strip()
            if not titulo and not url:
                continue
            resultados.append(FilaExcel(cabecera + desplazamiento, titulo, url))
        return resultados
    finally:
        libro.close()


def _inferir_emisor(host: str) -> str:
    host = (host or "").lower().rstrip(".")
    if host == "sunat.gob.pe" or host.endswith(".sunat.gob.pe"):
        return "SUNAT"
    if host == "mef.gob.pe" or host.endswith(".mef.gob.pe"):
        return "MEF"
    if host == "congreso.gob.pe" or host.endswith(".congreso.gob.pe"):
        return "Congreso de la República"
    if host == "comunidadandina.org" or host.endswith(".comunidadandina.org"):
        return "Comunidad Andina"
    if host == "elperuano.pe" or host.endswith(".elperuano.pe"):
        return "El Peruano"
    if host == "gob.pe" or host.endswith(".gob.pe"):
        return "Estado peruano"
    return ""


def _clasificar(titulo: str, host: str) -> tuple[str, int, str]:
    """Devuelve (tipo, nivel, nota) con una propuesta conservadora."""
    t = _sin_acentos(titulo).casefold()
    if re.search(r"\binformes?\b", t) and "sunat" in t:
        return "informe_sunat", 2, ""
    if re.search(r"\boficios?\b", t):
        return "oficio", 2, ""
    if "mef" in t and "convenio" in t:
        return "norma", 1, "página informativa del MEF sobre convenios; clasificación provisional."
    if any(
        palabra in t
        for palabra in (
            "charla",
            "preguntas frecuentes",
            "orientacion",
            "emprender",
            "ayuda",
            "guia",
        )
    ):
        return "informe_sunat", 2, "material de orientación/FAQ de SUNAT; nivel 2 provisional."
    if re.search(
        r"\b(rs|resolucion de superintendencia|d\.s\.|decreto supremo|"
        r"d\.leg\.|decreto legislativo|ley|reglamento|tuo|cdi|convenio|"
        r"decision|lir)\b",
        t,
    ):
        return "norma", 1, ""
    if host == "sunat.gob.pe" or host.endswith(".sunat.gob.pe"):
        return "informe_sunat", 2, "clasificación provisional; revisar tipo y nivel."
    return "norma", 1, "clasificación provisional; revisar tipo y nivel."


def _inferir_numero(titulo: str) -> tuple[str, str]:
    """Devuelve (numero, nota). Solo extrae identificadores literales del título."""
    informe = RE_INFORME.search(titulo)
    if informe:
        numero = _normalizar_espacios(informe.group(0))
        nota = ""
        if len(RE_INFORME.findall(titulo)) > 1:
            nota = "el título cita más de un informe; se usa el primero."
        return numero, nota

    oficio = RE_OFICIO.search(titulo)
    if oficio:
        numero = _normalizar_espacios(oficio.group(0))
        nota = ""
        if len(RE_OFICIO.findall(titulo)) > 1:
            nota = "el título cita más de un oficio; se usa el primero."
        return numero, nota

    rs = RE_RS.findall(titulo)
    if len(rs) == 1:
        return f"RS {rs[0]}", ""
    if len(rs) > 1:
        return "", "el título cita más de una RS; confirmar cuál corresponde al archivo."

    ds = RE_DS.findall(titulo)
    if len(ds) == 1:
        return f"D.S. {ds[0]}", ""
    if len(ds) > 1:
        return "", "el título cita más de un D.S.; confirmar cuál corresponde al archivo."

    dleg = RE_DLEG.findall(titulo)
    if len(dleg) == 1:
        return f"D.Leg. {dleg[0]}", ""
    dleg_largo = RE_DLEG_LARGO.findall(titulo)
    if len(dleg_largo) == 1:
        return f"D.Leg. {dleg_largo[0]}", ""

    decision = RE_DECISION.findall(titulo)
    if len(decision) == 1:
        return f"Decisión {decision[0]}", ""

    return "", ""


def _inferir_fecha(titulo: str) -> str:
    fechas: set[str] = set()
    for coincidencia in RE_FECHA_NUM.finditer(titulo):
        dia, mes, anio = (int(parte) for parte in coincidencia.groups())
        try:
            fechas.add(date(anio, mes, dia).isoformat())
        except ValueError:
            continue
    for coincidencia in RE_FECHA_TEXTO.finditer(titulo):
        dia, mes_texto, anio = coincidencia.groups()
        mes = MESES.get(_sin_acentos(mes_texto).casefold())
        if mes is None:
            continue
        try:
            fechas.add(date(int(anio), mes, int(dia)).isoformat())
        except ValueError:
            continue
    if len(fechas) == 1:
        return next(iter(fechas))
    return ""


def _inferir_sigla(numero: str) -> str:
    if not numero:
        return ""
    for patron in (
        r"Informes?\s+\d{1,6}-\d{4}",
        r"RS\s+\d{1,6}-\d{4}",
        r"D\.S\.\s+\d{1,6}-\d{4}",
        r"D\.Leg\.\s+\d{1,6}",
        r"Decisión\s+\d{1,4}",
        r"Oficios?\s+.*?-\d{4}",
    ):
        coincidencia = re.search(patron, numero, re.IGNORECASE)
        if coincidencia:
            return coincidencia.group(0)
    return ""


def inferir_metadata(titulo: str, url: str) -> tuple[dict[str, Any], list[str]]:
    """Propone metadatos sin inventar: lo dudoso queda como PENDIENTE."""
    host = urlsplit(url).hostname or ""
    tipo, nivel, nota = _clasificar(titulo, host)
    numero, nota_numero = _inferir_numero(titulo)
    fecha = _inferir_fecha(titulo)
    sigla = _inferir_sigla(numero)
    notas = [texto for texto in (nota, nota_numero) if texto]

    t = _sin_acentos(titulo).casefold()
    if "tuo" in t and numero:
        notas.append(
            "el título indica TUO; el número del TUO no figura en el título."
        )
    if fecha and "el peruano" in t:
        notas.append("fecha de El Peruano tomada del título; vigencia por confirmar.")

    metadata: dict[str, Any] = {
        "nivel": nivel,
        "tipo": tipo,
        "titulo": titulo,
        "numero": numero,
        "emisor": _inferir_emisor(host),
        "sigla": sigla,
        "fecha_publicacion": fecha,
        "vigente_desde": "",
        "vigente_hasta": "",
        "url_oficial": url,
        "tema": "",
        "postura": "",
        "es_prueba": False,
        "verificado": False,
    }
    if notas:
        metadata["nota"] = " ".join(notas)
    return metadata, campos_pendientes(metadata)


def _contiene_completar(valor: Any) -> bool:
    if isinstance(valor, str):
        return VALOR_COMPLETAR in valor
    if isinstance(valor, dict):
        return any(_contiene_completar(v) for v in valor.values())
    if isinstance(valor, (list, tuple)):
        return any(_contiene_completar(v) for v in valor)
    return False


def _es_pendiente(valor: Any) -> bool:
    return isinstance(valor, str) and valor.strip().upper() == VALOR_PENDIENTE


def campos_pendientes(
    meta: dict[str, Any], archivo_local: Path | None = None
) -> list[str]:
    """Campos que impiden confirmar el lote.

    Solo titulo, tipo y nivel son obligatorios. Los demás son opcionales:
    PENDIENTE en un opcional no bloquea, pero COMPLETAR en cualquier campo sí.
    La fuente necesita URL oficial, archivo declarado o documento local.
    """
    pendientes: set[str] = set()

    titulo = meta.get("titulo")
    if (
        not isinstance(titulo, str)
        or not titulo.strip()
        or _es_pendiente(titulo)
        or _contiene_completar(titulo)
    ):
        pendientes.add("titulo")

    nivel = meta.get("nivel")
    if type(nivel) is not int or not 1 <= nivel <= 5:
        pendientes.add("nivel")
    if meta.get("tipo") not in TIPOS_FUENTE:
        pendientes.add("tipo")
    if not isinstance(meta.get("es_prueba"), bool):
        pendientes.add("es_prueba")
    if not isinstance(meta.get("verificado"), bool):
        pendientes.add("verificado")

    url = meta.get("url_oficial")
    url_texto = url.strip() if isinstance(url, str) else ""
    url_valida = bool(url_texto) and not _es_pendiente(url_texto)
    archivo_meta = meta.get("archivo")
    archivo_texto = archivo_meta.strip() if isinstance(archivo_meta, str) else ""
    archivo_valido = bool(archivo_texto) and not _es_pendiente(archivo_texto)
    archivo_existe = archivo_local is not None and archivo_local.exists()
    if not (url_valida or archivo_valido or archivo_existe):
        pendientes.add("url_oficial")
    elif url_valida and not url_texto.startswith(("http://", "https://")):
        pendientes.add("url_oficial")

    for campo in ("numero", "emisor", "sigla", "tema", "postura", "archivo"):
        valor = meta.get(campo)
        if valor is None or valor == "":
            continue
        if not isinstance(valor, str) or _contiene_completar(valor):
            pendientes.add(campo)

    for campo in ("fecha_publicacion", "vigente_desde", "vigente_hasta"):
        valor = meta.get(campo)
        if valor is None or valor == "":
            continue
        if isinstance(valor, date):
            continue
        if not isinstance(valor, str):
            pendientes.add(campo)
            continue
        if _es_pendiente(valor):
            continue
        if _contiene_completar(valor):
            pendientes.add(campo)
            continue
        try:
            date.fromisoformat(valor)
        except ValueError:
            pendientes.add(campo)

    if _contiene_completar(meta.get("nota")):
        pendientes.add("nota")

    return [campo for campo in ORDEN_CAMPOS if campo in pendientes]


def _yaml_texto(valor: str) -> str:
    """Comillas dobles válidas en YAML, sin escapar Unicode."""
    return json.dumps(valor, ensure_ascii=False)


def _yaml_valor(valor: Any) -> str:
    if valor == VALOR_PENDIENTE:
        return VALOR_PENDIENTE
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, date):
        return valor.isoformat()
    if valor in (None, ""):
        return ""
    return _yaml_texto(str(valor))


def generar_meta_yaml(meta: dict[str, Any]) -> str:
    lineas = [
        f"nivel: {_yaml_valor(meta.get('nivel'))}",
        f"tipo: {_yaml_valor(meta.get('tipo'))}",
        f"titulo: {_yaml_texto(str(meta.get('titulo', '')))}",
        f"numero: {_yaml_valor(meta.get('numero'))}",
        f"emisor: {_yaml_valor(meta.get('emisor'))}",
        f"sigla: {_yaml_texto(str(meta.get('sigla') or ''))}",
        f"fecha_publicacion: {_yaml_valor(meta.get('fecha_publicacion'))}",
        f"vigente_desde: {_yaml_valor(meta.get('vigente_desde'))}",
        "vigente_hasta:",
        f"url_oficial: {_yaml_valor(meta.get('url_oficial'))}",
    ]
    if meta.get("archivo"):
        lineas.append(f"archivo: {_yaml_texto(str(meta['archivo']))}")
    lineas.extend([
        "tema:",
        "postura:",
        f"es_prueba: {_yaml_valor(meta.get('es_prueba'))}",
        f"verificado: {_yaml_valor(meta.get('verificado'))}",
    ])
    nota = meta.get("nota")
    if nota:
        lineas.append(f"nota: {_yaml_texto(str(nota))}")
    return "\n".join(lineas) + "\n"


def marcar_verificado(meta_path: Path) -> None:
    """Cambia verificado: false a true; solo tras la respuesta humana CONFIRMO."""
    texto = meta_path.read_text(encoding="utf-8")
    nuevo, reemplazos = re.subn(
        r'(?m)^(\s*verificado\s*:\s*)(?:false|False|"false"|\'false\')\s*(?:#.*)?$',
        r"\1true",
        texto,
    )
    if reemplazos != 1:
        raise ErrorImportacion(f"No se pudo marcar verificado en {meta_path}")
    meta_path.write_text(nuevo, encoding="utf-8")
    comprobado = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
    if not isinstance(comprobado, dict) or comprobado.get("verificado") is not True:
        raise ErrorImportacion(f"El archivo {meta_path} no quedó verificado.")


def extraer_texto_pdf(datos: bytes) -> str:
    try:
        lector = PdfReader(io.BytesIO(datos))
        if not lector.pages:
            raise ValueError("el PDF no contiene páginas")
        textos = [
            (pagina.extract_text() or "").strip() for pagina in lector.pages
        ]
    except Exception as exc:
        raise ErrorContenido(f"No se pudo leer el PDF: {exc}") from exc
    texto = "\n\n".join(parte for parte in textos if parte).strip()
    if not texto:
        raise ErrorContenido(
            "PDF sin texto extraíble (posible escaneado); no se aplica OCR."
        )
    return texto


BLOQUES_HTML = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
}
SALTAR_HTML = {"head", "script", "style", "noscript", "svg", "template"}


class _ExtractorTextoHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self.saltar = 0
        self.en_title = False
        self.titulo_pagina = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "title":
            self.en_title = True
        if tag in SALTAR_HTML:
            self.saltar += 1
            return
        if self.saltar:
            return
        if tag in BLOQUES_HTML:
            self.partes.append("\n\n")
        if tag == "li":
            self.partes.append("- ")
        if tag == "br":
            self.partes.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self.en_title = False
            return
        if tag in SALTAR_HTML:
            if self.saltar:
                self.saltar -= 1
            return
        if self.saltar:
            return
        if tag in BLOQUES_HTML:
            self.partes.append("\n\n")

    def handle_data(self, data: str) -> None:
        if self.en_title:
            self.titulo_pagina += data
            return
        if self.saltar:
            return
        self.partes.append(data)


def extraer_texto_html(html: str) -> str:
    extractor = _ExtractorTextoHTML()
    try:
        extractor.feed(html)
        extractor.close()
    except Exception as exc:
        raise ErrorContenido(f"No se pudo interpretar el HTML: {exc}") from exc
    lineas = [
        re.sub(r"[ \t\f\v]+", " ", linea).strip()
        for linea in "".join(extractor.partes).splitlines()
    ]
    texto = re.sub(r"\n{3,}", "\n\n", "\n".join(lineas)).strip()
    if not texto:
        raise ErrorContenido("La página no contiene texto extraíble.")
    return texto


def procesar_respuesta(
    respuesta: httpx.Response, url: str, titulo: str
) -> tuple[str, bytes]:
    """Devuelve (extensión, bytes exactos que se guardarán)."""
    datos = respuesta.content
    tipo_contenido = (
        (respuesta.headers.get("content-type") or "").split(";")[0].strip().lower()
    )
    parece_pdf = b"%PDF-" in datos[:1024]
    if parece_pdf or tipo_contenido == "application/pdf":
        if not parece_pdf:
            raise ErrorContenido(
                "el servidor anunció un PDF pero el contenido no empieza con %PDF-."
            )
        extraer_texto_pdf(datos)
        return ".pdf", datos

    ruta = urlsplit(url).path.lower()
    if ruta.endswith(".pdf"):
        raise ErrorContenido(
            f"se esperaba un PDF y llegó {tipo_contenido or 'contenido desconocido'}."
        )

    inicio = datos[:1024].lstrip().lower()
    es_html = tipo_contenido in {"text/html", "application/xhtml+xml"} or inicio.startswith(
        (b"<!doctype html", b"<html")
    )
    if es_html:
        texto = extraer_texto_html(respuesta.text)
        return ".md", f"# {titulo}\n\n{texto}\n".encode("utf-8")

    if tipo_contenido.startswith("text/"):
        texto = respuesta.text.strip()
        if not texto:
            raise ErrorContenido("La página no contiene texto extraíble.")
        return ".md", f"# {titulo}\n\n{texto}\n".encode("utf-8")

    raise ErrorContenido(
        f"tipo de contenido no soportado: {tipo_contenido or 'desconocido'}."
    )


def _slugify(texto: str) -> str:
    normalizado = _sin_acentos(texto).lower()
    slug = re.sub(r"[^a-z0-9]+", "_", normalizado).strip("_")
    slug = re.sub(r"_+", "_", slug)
    if len(slug) > 80:
        recortado = slug[:80].rsplit("_", 1)[0]
        slug = recortado or slug[:80]
    return slug.strip("_")


def generar_slug(titulo: str, usados: set[str]) -> str:
    base = _slugify(titulo) or "fuente"
    if base in RESERVADOS_WINDOWS:
        base = f"fuente_{base}"
    candidato = base
    indice = 2
    while candidato.casefold() in usados:
        candidato = f"{base}_{indice}"
        indice += 1
    usados.add(candidato.casefold())
    return candidato


def _escribir_atomico(destino: Path, datos: bytes) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    temporal.write_bytes(datos)
    temporal.replace(destino)


def _indexar_urls(corpus: Path) -> dict[str, Path]:
    indice: dict[str, Path] = {}
    if not corpus.is_dir():
        return indice
    for meta_path in corpus.rglob("*.meta.yaml"):
        try:
            meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(meta, dict):
            continue
        url = meta.get("url_oficial")
        if not isinstance(url, str) or not url.strip():
            continue
        if url.strip().upper() == VALOR_PENDIENTE:
            continue
        normalizada = normalizar_url(url)
        if normalizada is None:
            continue
        indice.setdefault(clave_url(normalizada), meta_path)
    return indice


def _indexar_sha(corpus: Path) -> dict[str, Path]:
    indice: dict[str, Path] = {}
    if not corpus.is_dir():
        return indice
    for archivo in corpus.rglob("*"):
        if not archivo.is_file():
            continue
        if archivo.name.endswith(".meta.yaml") or archivo.suffix.lower() not in {
            ".pdf",
            ".md",
            ".txt",
        }:
            continue
        try:
            indice.setdefault(hashlib.sha256(archivo.read_bytes()).hexdigest(), archivo)
        except OSError:
            continue
    return indice


def _stems_existentes(corpus: Path) -> set[str]:
    usados: set[str] = set()
    if not corpus.is_dir():
        return usados
    for archivo in corpus.rglob("*"):
        if not archivo.is_file():
            continue
        if archivo.name.endswith(".meta.yaml"):
            usados.add(archivo.name[: -len(".meta.yaml")].casefold())
        elif archivo.suffix.lower() in {".pdf", ".md", ".txt"}:
            usados.add(archivo.stem.casefold())
    return usados


def _archivo_de_meta(meta_path: Path, corpus: Path) -> Path | None:
    """Localiza el documento asociado a una ficha, si realmente existe."""
    candidatos: list[Path] = []
    try:
        meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        meta = None
    if isinstance(meta, dict):
        declarado = meta.get("archivo")
        if isinstance(declarado, str) and declarado.strip():
            if declarado.strip().upper() != VALOR_PENDIENTE:
                ruta = Path(declarado.strip())
                if ruta.is_absolute():
                    candidatos.append(ruta)
                else:
                    candidatos.extend((meta_path.parent / ruta, corpus / ruta))
    base = meta_path.name[: -len(".meta.yaml")]
    candidatos.extend(
        meta_path.with_name(base + extension)
        for extension in (".pdf", ".md", ".txt")
    )
    for candidato in candidatos:
        if candidato.is_file():
            return candidato
    return None


def debe_reintentar_fuente(meta_path: Path | None, corpus: Path) -> bool:
    """Solo se recuperan las fuentes que todavía no tienen documento local."""
    return meta_path is None or _archivo_de_meta(meta_path, corpus) is None


def debe_usar_playwright(
    status_code: int, dominio_es_permitido: bool, archivo_existe: bool
) -> bool:
    """El navegador es el último recurso para un 403 permitido y sin archivo."""
    return status_code == 403 and dominio_es_permitido and not archivo_existe


def raiz_dominio(url: str) -> str:
    partes = urlsplit(url)
    return urlunsplit((partes.scheme, partes.netloc, "/", "", ""))


def cabeceras_navegador(url: str) -> dict[str, str]:
    """Cabeceras de navegación completas para reintentar un HTTP 403."""
    return {
        "User-Agent": USER_AGENT,
        "Accept": ACCEPT_NAVEGADOR,
        "Accept-Language": ACCEPT_LANGUAGE,
        "Referer": raiz_dominio(url),
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
    }


def descargar(
    url: str,
    cliente: httpx.Client,
    limitador: Limitador,
    max_reintentos: int = 2,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    ultimo_error: Exception | None = None
    for intento in range(max_reintentos + 1):
        limitador.esperar()
        try:
            respuesta = cliente.get(url, headers=headers)
        except httpx.HTTPError as exc:
            ultimo_error = exc
            if intento < max_reintentos:
                continue
            raise ErrorImportacion(
                f"error de red: {type(exc).__name__}: {exc}"
            ) from exc
        if respuesta.status_code in {429, 500, 502, 503, 504} and intento < max_reintentos:
            ultimo_error = ErrorImportacion(f"HTTP {respuesta.status_code}")
            continue
        return respuesta
    raise ErrorImportacion(str(ultimo_error) if ultimo_error else "error de descarga")


def reintentar_403(
    url: str, cliente: httpx.Client, limitador: Limitador
) -> httpx.Response:
    """Toma cookies en la portada y repite la URL como un navegador."""
    headers = cabeceras_navegador(url)
    try:
        descargar(
            raiz_dominio(url),
            cliente,
            limitador,
            max_reintentos=0,
            headers=headers,
        )
    except ErrorImportacion:
        # La URL original aún puede responder aunque la portada falle.
        pass
    return descargar(
        url, cliente, limitador, max_reintentos=0, headers=headers
    )


class DescargadorPlaywright:
    """Último recurso para 403: un solo Edge headless, sin descargar browsers."""

    def __init__(self) -> None:
        self._gestor: Any = None
        self._navegador: Any = None
        self._contexto: Any = None
        self._error: str | None = None

    @staticmethod
    def _cargar_sync_playwright() -> Any:
        from playwright.sync_api import sync_playwright

        return sync_playwright

    def _iniciar(self) -> None:
        if self._contexto is not None:
            return
        if self._error is not None:
            raise ErrorImportacion(self._error)
        try:
            sync_playwright = self._cargar_sync_playwright()
        except ImportError as exc:
            self._error = INSTALACION_PLAYWRIGHT
            raise ErrorImportacion(self._error) from exc
        try:
            self._gestor = sync_playwright().start()
            self._navegador = self._gestor.chromium.launch(
                channel="msedge", headless=True
            )
            self._contexto = self._navegador.new_context(
                accept_downloads=True,
                locale="es-PE",
                user_agent=USER_AGENT,
                extra_http_headers={
                    "Accept": ACCEPT_NAVEGADOR,
                    "Accept-Language": ACCEPT_LANGUAGE,
                },
            )
        except Exception as exc:
            self.close()
            self._error = f"no se pudo iniciar Edge con Playwright: {exc}"
            raise ErrorImportacion(self._error) from exc

    def descargar(self, url: str, titulo: str) -> ContenidoNavegador:
        """Abre una sola página y devuelve el PDF o su texto visible."""
        self._iniciar()
        pagina = None
        descargas: list[Any] = []
        try:
            pagina = self._contexto.new_page()
            pagina.set_default_timeout(TIMEOUT_NAVEGADOR_MS)
            pagina.on("download", lambda descarga: descargas.append(descarga))
            respuesta = None
            try:
                respuesta = pagina.goto(
                    url,
                    referer=raiz_dominio(url),
                    wait_until="domcontentloaded",
                    timeout=TIMEOUT_NAVEGADOR_MS,
                )
            except Exception as exc:
                # Chromium/Edge aborta la navegación cuando inicia una descarga.
                if not descargas:
                    raise ErrorImportacion(
                        f"Playwright no pudo abrir la URL: {exc}"
                    ) from exc

            if descargas:
                descarga = descargas[0]
                fallo = descarga.failure()
                if fallo:
                    raise ErrorImportacion(f"la descarga con Edge falló: {fallo}")
                datos = Path(descarga.path()).read_bytes()
                extraer_texto_pdf(datos)
                return ContenidoNavegador(".pdf", datos, descarga.url)

            url_final = respuesta.url if respuesta is not None else pagina.url
            if respuesta is not None:
                if respuesta.status == 403:
                    raise ErrorImportacion(
                        "Playwright también recibió bloqueado (HTTP 403)."
                    )
                if not 200 <= respuesta.status < 300:
                    raise ErrorImportacion(
                        f"Playwright recibió HTTP {respuesta.status}."
                    )
                tipo = (
                    (respuesta.headers.get("content-type") or "")
                    .split(";")[0]
                    .strip()
                    .lower()
                )
                if tipo == "application/pdf":
                    datos = respuesta.body()
                    extraer_texto_pdf(datos)
                    return ContenidoNavegador(".pdf", datos, url_final)

            texto = pagina.locator("body").inner_text(
                timeout=TIMEOUT_NAVEGADOR_MS
            ).strip()
            if not texto:
                raise ErrorContenido(
                    "La página abierta con Playwright no contiene texto visible."
                )
            datos = f"# {titulo}\n\n{texto}\n".encode("utf-8")
            return ContenidoNavegador(".md", datos, url_final)
        except ErrorImportacion:
            raise
        except Exception as exc:
            raise ErrorImportacion(
                f"error de Playwright ({type(exc).__name__}): {exc}"
            ) from exc
        finally:
            if pagina is not None:
                try:
                    pagina.close()
                except Exception:
                    pass

    def close(self) -> None:
        """Cierra contexto, navegador y driver; es seguro llamarlo más de una vez."""
        for objeto, metodo in (
            (self._contexto, "close"),
            (self._navegador, "close"),
            (self._gestor, "stop"),
        ):
            if objeto is not None:
                try:
                    getattr(objeto, metodo)()
                except Exception:
                    pass
        self._contexto = None
        self._navegador = None
        self._gestor = None


def _motivo_http(respuesta: httpx.Response) -> str:
    if respuesta.status_code == 404:
        return "HTTP 404 (no encontrado)"
    if respuesta.status_code in {401, 403}:
        return f"bloqueado (HTTP {respuesta.status_code})"
    if respuesta.status_code == 429:
        return "HTTP 429 (límite de peticiones)"
    return f"HTTP {respuesta.status_code}"


def _resultado_desde_fuente(
    fuente: Fuente,
    estado: str,
    *,
    motivo: str = "",
    archivo: str = "",
) -> Resultado:
    return Resultado(
        estado=estado,
        titulo=fuente.titulo,
        url=fuente.url,
        motivo=motivo,
        archivo=archivo,
        nivel=fuente.metadata.get("nivel", ""),
        tipo=str(fuente.metadata.get("tipo", "")),
        numero=str(fuente.metadata.get("numero", "")),
        pendientes=fuente.pendientes,
    )


def _linea_progreso(resultado: Resultado) -> str:
    detalle = resultado.motivo or resultado.archivo
    return f"[{resultado.estado}] {resultado.titulo}: {detalle}"


def ejecutar_importacion(
    excel: Path,
    sitios: Path,
    corpus: Path,
    reporte_path: Path,
    *,
    dry_run: bool,
    cliente: httpx.Client | None = None,
    limitador: Limitador | None = None,
    progreso: Callable[[str], None] | None = None,
    navegador: DescargadorPlaywright | None = None,
) -> Reporte:
    """Recupera solo fuentes sin archivo y escribe metadatos sin verificar."""
    dominios = cargar_dominios(sitios)
    filas = leer_fuentes(excel)
    reporte = Reporte(modo="dry-run" if dry_run else "descarga real", excel=excel)

    corpus.mkdir(parents=True, exist_ok=True)
    urls_existentes = _indexar_urls(corpus)
    shas_existentes = _indexar_sha(corpus)
    usados = _stems_existentes(corpus)
    vistos: dict[str, FilaExcel] = {}

    cliente_propio = False
    if not dry_run and cliente is None:
        cliente = httpx.Client(
            timeout=httpx.Timeout(60.0),
            follow_redirects=True,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/pdf,*/*;q=0.8",
                "Accept-Language": "es-PE,es;q=0.9,en;q=0.8",
            },
        )
        cliente_propio = True
    if not dry_run and navegador is None:
        navegador = DescargadorPlaywright()
    limitador = limitador or Limitador(1.0)

    def anotar(resultado: Resultado) -> None:
        reporte.todos.append(resultado)
        if progreso is not None:
            progreso(_linea_progreso(resultado))

    try:
        for fila in filas:
            if not fila.titulo and not fila.url:
                continue
            if not fila.titulo:
                resultado = Resultado(
                    estado="fallido",
                    titulo="",
                    url=fila.url,
                    motivo="falta título en la hoja 'Fuentes'.",
                )
                reporte.fallidos.append(resultado)
                anotar(resultado)
                continue
            if not fila.url:
                resultado = Resultado(
                    estado="fallido",
                    titulo=fila.titulo,
                    url="",
                    motivo="falta enlace en la hoja 'Fuentes'.",
                )
                reporte.fallidos.append(resultado)
                anotar(resultado)
                continue

            normalizada = normalizar_url(fila.url)
            if normalizada is None:
                resultado = Resultado(
                    estado="fallido",
                    titulo=fila.titulo,
                    url=fila.url,
                    motivo="URL inválida o con esquema no permitido.",
                )
                reporte.fallidos.append(resultado)
                anotar(resultado)
                continue

            clave = clave_url(normalizada)
            if clave in vistos:
                resultado = Resultado(
                    estado="duplicado",
                    titulo=fila.titulo,
                    url=normalizada,
                    motivo=f"URL duplicada en la fila {vistos[clave].fila}.",
                )
                reporte.duplicados.append(resultado)
                anotar(resultado)
                continue
            vistos[clave] = fila

            host = urlsplit(normalizada).hostname or ""
            permitida = dominio_permitido(host, dominios)
            fuente = Fuente(
                fila=fila.fila,
                titulo=fila.titulo,
                url=normalizada,
                clave=clave,
                host=host,
                permitida=permitida,
            )
            if not permitida:
                resultado = _resultado_desde_fuente(
                    fuente,
                    "fuera de lista",
                    motivo=f"dominio no permitido: {host}",
                )
                reporte.fuera_lista.append(resultado)
                anotar(resultado)
                continue

            fuente.metadata, fuente.pendientes = inferir_metadata(
                fuente.titulo, fuente.url
            )

            if dry_run:
                existente = urls_existentes.get(clave)
                if not debe_reintentar_fuente(existente, corpus):
                    archivo_existente = _archivo_de_meta(existente, corpus)
                    resultado = _resultado_desde_fuente(
                        fuente,
                        "duplicado",
                        motivo=f"URL ya importada en {existente.name}.",
                        archivo=str(archivo_existente or existente),
                    )
                    reporte.duplicados.append(resultado)
                    anotar(resultado)
                    continue
                slug = generar_slug(fuente.titulo, usados)
                extension = ".pdf" if urlsplit(fuente.url).path.lower().endswith(".pdf") else ".md"
                resultado = _resultado_desde_fuente(
                    fuente, "listo", archivo=f"{slug}{extension}"
                )
                reporte.listos.append(resultado)
                if fuente.pendientes:
                    reporte.pendientes.append(resultado)
                else:
                    reporte.completos.append(resultado)
                anotar(resultado)
                continue

            existente = urls_existentes.get(clave)
            if not debe_reintentar_fuente(existente, corpus):
                archivo_existente = _archivo_de_meta(existente, corpus)
                resultado = _resultado_desde_fuente(
                    fuente,
                    "duplicado",
                    motivo=f"URL ya importada en {existente.name}.",
                    archivo=str(archivo_existente or existente),
                )
                reporte.duplicados.append(resultado)
                anotar(resultado)
                continue

            contenido_navegador: ContenidoNavegador | None = None
            try:
                respuesta = descargar(fuente.url, cliente, limitador)
                if respuesta.status_code == 403:
                    respuesta = reintentar_403(fuente.url, cliente, limitador)
            except ErrorImportacion as exc:
                resultado = _resultado_desde_fuente(
                    fuente, "fallido", motivo=str(exc)
                )
                reporte.fallidos.append(resultado)
                anotar(resultado)
                continue

            if debe_usar_playwright(
                respuesta.status_code,
                fuente.permitida,
                archivo_existe=False,
            ):
                try:
                    contenido_navegador = navegador.descargar(
                        fuente.url, fuente.titulo
                    )
                except ErrorImportacion as exc:
                    resultado = _resultado_desde_fuente(
                        fuente,
                        "fallido",
                        motivo=(
                            f"{_motivo_http(respuesta)} tras el reintento; {exc}"
                        ),
                    )
                    reporte.fallidos.append(resultado)
                    anotar(resultado)
                    continue

            if contenido_navegador is None:
                if not 200 <= respuesta.status_code < 300:
                    resultado = _resultado_desde_fuente(
                        fuente, "fallido", motivo=_motivo_http(respuesta)
                    )
                    reporte.fallidos.append(resultado)
                    anotar(resultado)
                    continue
                url_final = str(respuesta.url)
            else:
                url_final = contenido_navegador.url_final

            host_final = urlsplit(url_final).hostname
            if host_final and not dominio_permitido(host_final, dominios):
                resultado = _resultado_desde_fuente(
                    fuente,
                    "fallido",
                    motivo=f"redirigido fuera de lista: {host_final}",
                )
                reporte.fallidos.append(resultado)
                anotar(resultado)
                continue

            if contenido_navegador is not None:
                extension = contenido_navegador.extension
                datos = contenido_navegador.datos
            else:
                try:
                    extension, datos = procesar_respuesta(
                        respuesta, fuente.url, fuente.titulo
                    )
                except ErrorContenido as exc:
                    resultado = _resultado_desde_fuente(
                        fuente, "fallido", motivo=str(exc)
                    )
                    reporte.fallidos.append(resultado)
                    anotar(resultado)
                    continue

            sha = hashlib.sha256(datos).hexdigest()
            existente_sha = shas_existentes.get(sha)
            if existente_sha is not None:
                resultado = _resultado_desde_fuente(
                    fuente,
                    "duplicado",
                    motivo=f"mismo sha256 que {existente_sha.name}.",
                    archivo=str(existente_sha),
                )
                reporte.duplicados.append(resultado)
                anotar(resultado)
                continue

            slug = generar_slug(fuente.titulo, usados)
            archivo = corpus / f"{slug}{extension}"
            meta_path = corpus / f"{slug}.meta.yaml"
            try:
                _escribir_atomico(archivo, datos)
                meta_path.write_text(
                    generar_meta_yaml(fuente.metadata), encoding="utf-8"
                )
            except OSError as exc:
                if archivo.exists():
                    archivo.unlink(missing_ok=True)
                resultado = _resultado_desde_fuente(
                    fuente, "fallido", motivo=f"no se pudo escribir: {exc}"
                )
                reporte.fallidos.append(resultado)
                anotar(resultado)
                continue

            urls_existentes[clave] = meta_path
            shas_existentes[sha] = archivo
            resultado = _resultado_desde_fuente(
                fuente, "descargado", archivo=str(archivo)
            )
            reporte.descargados.append(resultado)
            if fuente.pendientes:
                reporte.pendientes.append(resultado)
            else:
                reporte.completos.append(resultado)
            anotar(resultado)
    finally:
        if navegador is not None:
            navegador.close()
        if cliente_propio and cliente is not None:
            cliente.close()

    escribir_reporte(reporte_path, reporte)
    return reporte


def _titulo_desde_nombre(archivo: Path) -> str:
    titulo = re.sub(r"[_-]+", " ", archivo.stem)
    titulo = re.sub(r"\s+", " ", titulo).strip()
    if not titulo:
        titulo = archivo.stem
    return titulo[:1].upper() + titulo[1:]


def registrar_locales(
    corpus: Path,
    reporte_path: Path | None = None,
    *,
    salida: Callable[[str], None] = print,
) -> Reporte:
    """Crea una ficha .meta.yaml para cada PDF local sin metadatos.

    No adivina nivel, tipo ni fechas: solo usa el nombre del archivo como
    título provisional y deja el resto en PENDIENTE para revisión humana.
    """
    reporte = Reporte(modo="registro local", excel=corpus)
    if not corpus.is_dir():
        reporte.fallidos.append(
            Resultado(
                estado="fallido",
                titulo="Corpus",
                url=str(corpus),
                motivo="la carpeta del corpus no existe.",
            )
        )
        _escribir_reporte_local(reporte_path, reporte)
        imprimir_fallidos(reporte.fallidos)
        return reporte

    pdfs = sorted(
        pdf
        for pdf in corpus.rglob("*.pdf")
        if pdf.is_file() and "no_usar" not in pdf.parts
    )
    for pdf in pdfs:
        meta_path = pdf.with_suffix(".meta.yaml")
        alternativo = pdf.with_suffix(pdf.suffix + ".meta.yaml")
        if meta_path.exists() or alternativo.exists():
            existente = meta_path if meta_path.exists() else alternativo
            reporte.duplicados.append(
                Resultado(
                    estado="ya registrado",
                    titulo=_titulo_desde_nombre(pdf),
                    url="",
                    archivo=str(existente),
                )
            )
            continue
        try:
            relativo = pdf.relative_to(corpus).as_posix()
        except ValueError:
            relativo = pdf.name
        titulo = _titulo_desde_nombre(pdf)
        meta: dict[str, Any] = {
            "nivel": VALOR_PENDIENTE,
            "tipo": VALOR_PENDIENTE,
            "titulo": titulo,
            "numero": VALOR_PENDIENTE,
            "emisor": VALOR_PENDIENTE,
            "sigla": "",
            "fecha_publicacion": VALOR_PENDIENTE,
            "vigente_desde": VALOR_PENDIENTE,
            "vigente_hasta": "",
            "url_oficial": VALOR_PENDIENTE,
            "archivo": relativo,
            "tema": "",
            "postura": "",
            "es_prueba": False,
            "verificado": False,
            "nota": (
                "ficha creada automáticamente desde el nombre del archivo; "
                "completar nivel, tipo y datos de la fuente."
            ),
        }
        try:
            meta_path.write_text(generar_meta_yaml(meta), encoding="utf-8")
        except OSError as exc:
            reporte.fallidos.append(
                Resultado(
                    estado="fallido",
                    titulo=titulo,
                    url=str(pdf),
                    motivo=f"no se pudo escribir {meta_path.name}: {exc}",
                )
            )
            continue
        resultado = Resultado(
            estado="ficha creada",
            titulo=titulo,
            url="",
            archivo=str(meta_path),
            nivel=VALOR_PENDIENTE,
            tipo=VALOR_PENDIENTE,
            pendientes=campos_pendientes(meta, pdf),
        )
        reporte.fichas.append(resultado)
        reporte.pendientes.append(resultado)

    _escribir_reporte_local(reporte_path, reporte)
    salida(f"PDFs revisados: {len(pdfs)}")
    salida(f"Fichas creadas: {len(reporte.fichas)}")
    salida(f"Ya registrados: {len(reporte.duplicados)}")
    salida(f"Fallidos: {len(reporte.fallidos)}")
    if reporte.fichas:
        imprimir_tabla(reporte.fichas)
    imprimir_fallidos(reporte.fallidos)
    return reporte


def _escribir_reporte_local(ruta: Path | None, reporte: Reporte) -> None:
    if ruta is None:
        return
    ruta.parent.mkdir(parents=True, exist_ok=True)
    lineas = [
        "Registro de fuentes locales",
        f"Fecha: {datetime.now().isoformat(timespec='seconds')}",
        f"Corpus: {reporte.excel}",
        "",
        f"Fichas creadas: {len(reporte.fichas)}",
        f"Ya registrados: {len(reporte.duplicados)}",
        f"Fallidos: {len(reporte.fallidos)}",
        "",
        "## Fichas creadas",
    ]
    if reporte.fichas:
        lineas.extend(_linea_item(item) for item in reporte.fichas)
    else:
        lineas.append("_Ninguna._")
    lineas.extend(["", "## Ya registrados"])
    if reporte.duplicados:
        lineas.extend(
            f"- {item.archivo} | {item.titulo}" for item in reporte.duplicados
        )
    else:
        lineas.append("_Ninguno._")
    lineas.extend(["", "## Fallidos"])
    if reporte.fallidos:
        lineas.extend(
            f"- {item.titulo} | {item.url or '(sin URL)'} | {item.motivo}"
            for item in reporte.fallidos
        )
    else:
        lineas.append("_Ninguno._")
    ruta.write_text("\n".join(lineas) + "\n", encoding="utf-8")


def _linea_item(item: Resultado) -> str:
    pendientes = ", ".join(item.pendientes) if item.pendientes else "ninguno"
    return (
        f"- {item.archivo or '(sin archivo)'} | {item.titulo} | "
        f"nivel {item.nivel or '-'} | {item.tipo or '-'} | "
        f"número {item.numero or '-'} | pendientes: {pendientes}"
    )


def _celda_tabla(valor: Any) -> str:
    texto = str(valor).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    return texto.strip()


def escribir_reporte(ruta: Path, reporte: Reporte) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    lineas = [
        "Importación de fuentes",
        f"Fecha: {datetime.now().isoformat(timespec='seconds')}",
        f"Excel: {reporte.excel}",
        f"Modo: {reporte.modo}",
        "",
        f"Descargados: {len(reporte.descargados)}",
        f"Duplicados: {len(reporte.duplicados)}",
        f"Fuera de lista: {len(reporte.fuera_lista)}",
        f"Fallidos: {len(reporte.fallidos)}",
        f"Con meta completo: {len(reporte.completos)}",
        f"Con pendientes: {len(reporte.pendientes)}",
    ]
    if reporte.modo == "dry-run":
        lineas.append(f"Por descargar: {len(reporte.listos)}")
    lineas.append("")

    def seccion(titulo: str, items: list[Resultado], detalle: Callable[[Resultado], str]) -> None:
        lineas.append(f"## {titulo}")
        if not items:
            lineas.append("_Ninguno._")
        else:
            lineas.extend(detalle(item) for item in items)
        lineas.append("")

    if reporte.modo == "dry-run":
        seccion(
            "Por descargar",
            reporte.listos,
            lambda item: (
                f"- {item.titulo} | {item.url} | nivel {item.nivel} | "
                f"{item.tipo} | número {item.numero} | pendientes: "
                f"{', '.join(item.pendientes) if item.pendientes else 'ninguno'}"
            ),
        )
    else:
        seccion(
            "Descargados",
            reporte.descargados,
            lambda item: f"- {item.archivo} | {item.titulo} | {item.url}",
        )

    seccion(
        "Duplicados",
        reporte.duplicados,
        lambda item: f"- {item.titulo} | {item.url} | {item.motivo}",
    )
    seccion(
        "Fuera de lista",
        reporte.fuera_lista,
        lambda item: f"- {item.titulo} | {item.url} | {item.motivo}",
    )
    lineas.append("## Fallidos")
    if reporte.fallidos:
        lineas.append("| # | Título | URL | Motivo |")
        lineas.append("|---|---|---|---|")
        for indice, item in enumerate(reporte.fallidos, 1):
            lineas.append(
                f"| {indice} | {_celda_tabla(item.titulo)} | "
                f"{_celda_tabla(item.url)} | {_celda_tabla(item.motivo)} |"
            )
    else:
        lineas.append("_Ninguno._")
    lineas.append("")
    seccion("Con meta completo", reporte.completos, _linea_item)
    seccion("Con pendientes", reporte.pendientes, _linea_item)

    ruta.write_text("\n".join(lineas) + "\n", encoding="utf-8")


def _recortar(texto: Any, ancho: int) -> str:
    valor = str(texto)
    if len(valor) <= ancho:
        return valor
    return valor[: max(0, ancho - 1)] + "…"


def imprimir_resumen(reporte: Reporte) -> None:
    print(f"Modo: {reporte.modo}")
    print(f"Excel: {reporte.excel}")
    print(f"Descargados: {len(reporte.descargados)}")
    print(f"Duplicados: {len(reporte.duplicados)}")
    print(f"Fuera de lista: {len(reporte.fuera_lista)}")
    print(f"Fallidos: {len(reporte.fallidos)}")
    print(f"Con meta completo: {len(reporte.completos)}")
    print(f"Con pendientes: {len(reporte.pendientes)}")
    if reporte.modo == "dry-run":
        print(f"Por descargar: {len(reporte.listos)}")


def imprimir_tabla(resultados: list[Resultado]) -> None:
    print("")
    print(
        f"{'#':>3}  {'ESTADO':14}  {'NIVEL':>5}  {'TIPO':15}  "
        f"{'TÍTULO':50}  PENDIENTES"
    )
    for indice, item in enumerate(resultados, start=1):
        pendientes = ", ".join(item.pendientes) if item.pendientes else "ninguno"
        print(
            f"{indice:>3}  {_recortar(item.estado, 14):14}  "
            f"{_recortar(item.nivel, 5):>5}  {_recortar(item.tipo, 15):15}  "
            f"{_recortar(item.titulo, 50):50}  {_recortar(pendientes, 60)}"
        )


def imprimir_fallidos(resultados: list[Resultado]) -> None:
    if not resultados:
        return
    print("")
    print("Fallidos:")
    print(f"{'#':>3}  {'TÍTULO':45}  {'URL':55}  MOTIVO")
    for indice, item in enumerate(resultados, start=1):
        print(
            f"{indice:>3}  {_recortar(item.titulo, 45):45}  "
            f"{_recortar(item.url or '(sin URL)', 55):55}  "
            f"{_recortar(item.motivo, 80)}"
        )


def _metas_del_excel(excel: Path, corpus: Path) -> list[tuple[Path, dict[str, Any]]]:
    filas = leer_fuentes(excel)
    claves: set[str] = set()
    for fila in filas:
        if not fila.url:
            continue
        normalizada = normalizar_url(fila.url)
        if normalizada is not None:
            claves.add(clave_url(normalizada))
    metas: list[tuple[Path, dict[str, Any]]] = []
    for meta_path in sorted(corpus.glob("*.meta.yaml")):
        try:
            meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(meta, dict):
            continue
        url = meta.get("url_oficial")
        if not isinstance(url, str) or not url.strip():
            continue
        if url.strip().upper() == VALOR_PENDIENTE:
            continue
        normalizada = normalizar_url(url)
        if normalizada is None or clave_url(normalizada) not in claves:
            continue
        metas.append((meta_path, meta))
    return metas


def _agregar_reporte_confirmacion(
    ruta: Path,
    estado: str,
    filas: list[tuple[Path, dict[str, Any], list[str]]],
) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("a", encoding="utf-8") as archivo:
        archivo.write("\n\n## Confirmación por lote\n")
        archivo.write(f"Fecha: {datetime.now().isoformat(timespec='seconds')}\n")
        archivo.write(f"Resultado: {estado}\n")
        for meta_path, meta, pendientes in filas:
            detalle = ", ".join(pendientes) if pendientes else "ninguno"
            archivo.write(
                f"- {meta_path.name} | {meta.get('titulo', '')} | "
                f"nivel {meta.get('nivel', '')} | pendientes: {detalle}\n"
            )


def ejecutar_confirmacion(
    excel: Path,
    corpus: Path,
    reporte_path: Path,
    *,
    input_fn: Callable[[str], str] = input,
    salida: Callable[[str], None] = print,
) -> int:
    metas = _metas_del_excel(excel, corpus)
    if not metas:
        salida("No hay metadatos importados desde el Excel para confirmar.")
        _agregar_reporte_confirmacion(reporte_path, "sin metadatos", [])
        return 0

    salida("Archivo | Título | Nivel | Campos pendientes")
    elegibles: list[tuple[Path, dict[str, Any], list[str]]] = []
    filas_reporte: list[tuple[Path, dict[str, Any], list[str]]] = []
    for meta_path, meta in metas:
        pendientes = campos_pendientes(meta)
        filas_reporte.append((meta_path, meta, pendientes))
        if meta.get("verificado") is True:
            salida(f"{meta_path.name} | {meta.get('titulo', '')} | {meta.get('nivel', '')} | ya verificado")
            continue
        detalle = ", ".join(pendientes) if pendientes else "ninguno"
        salida(f"{meta_path.name} | {meta.get('titulo', '')} | {meta.get('nivel', '')} | {detalle}")
        if not pendientes:
            elegibles.append((meta_path, meta, pendientes))

    if not elegibles:
        salida("No hay metadatos sin PENDIENTE ni COMPLETAR para confirmar.")
        _agregar_reporte_confirmacion(reporte_path, "sin elegibles", filas_reporte)
        return 0

    try:
        respuesta = input_fn(
            f"Escribe CONFIRMO para marcar {len(elegibles)} metadato(s): "
        )
    except (EOFError, KeyboardInterrupt):
        respuesta = ""

    if respuesta.strip() != "CONFIRMO":
        salida("Confirmación cancelada; no se modificó ningún archivo.")
        _agregar_reporte_confirmacion(reporte_path, "cancelada", filas_reporte)
        return 0

    for meta_path, _meta, _pendientes in elegibles:
        marcar_verificado(meta_path)
    salida(f"Verificados: {len(elegibles)}.")
    _agregar_reporte_confirmacion(reporte_path, "confirmada", filas_reporte)
    return 0


def _resolver_ruta(ruta: Path) -> Path:
    if ruta.is_absolute():
        return ruta
    if ruta.exists():
        return ruta.resolve()
    return (RAIZ_REPO / ruta).resolve()


def _configurar_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _configurar_stdout()
    parser = argparse.ArgumentParser(
        description=(
            "Importa fuentes desde la hoja 'Fuentes' del Excel del gerente. "
            "No ingesta documentos."
        )
    )
    parser.add_argument(
        "--excel",
        type=Path,
        default=EXCEL_POR_DEFECTO,
        help="Ruta del Excel (por defecto: docs/bateria_consultas_ff.xlsx).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Muestra qué se descargaría, sin usar la red ni escribir archivos.",
    )
    parser.add_argument(
        "--confirmar-lote",
        action="store_true",
        help=(
            "Muestra los metadatos importados y pide escribir CONFIRMO para "
            "poner verificado: true en los que no tienen pendientes."
        ),
    )
    parser.add_argument(
        "--registrar-locales",
        action="store_true",
        help=(
            "Crea fichas .meta.yaml para los PDF de --corpus que aún no tienen "
            "metadatos; no descarga ni verifica nada."
        ),
    )
    parser.add_argument(
        "--sitios",
        type=Path,
        default=SITIOS_POR_DEFECTO,
        help="Archivo YAML con los dominios permitidos.",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=CORPUS_POR_DEFECTO,
        help="Carpeta destino del corpus oficial.",
    )
    parser.add_argument(
        "--reporte",
        type=Path,
        default=REPORTE_POR_DEFECTO,
        help="Ruta del informe de texto.",
    )
    args = parser.parse_args(argv)

    if sum(
        bool(valor)
        for valor in (args.dry_run, args.confirmar_lote, args.registrar_locales)
    ) > 1:
        parser.error(
            "--dry-run, --confirmar-lote y --registrar-locales no se pueden usar juntos."
        )

    excel = _resolver_ruta(args.excel)
    sitios = _resolver_ruta(args.sitios)
    corpus = _resolver_ruta(args.corpus)
    reporte_path = _resolver_ruta(args.reporte)

    try:
        if args.registrar_locales:
            registrar_locales(corpus, reporte_path)
            print(f"Informe: {reporte_path}")
            return 0
        if args.confirmar_lote:
            return ejecutar_confirmacion(excel, corpus, reporte_path)
        reporte = ejecutar_importacion(
            excel,
            sitios,
            corpus,
            reporte_path,
            dry_run=args.dry_run,
            progreso=None if args.dry_run else print,
        )
    except ErrorImportacion as exc:
        print(f"Error: {exc}")
        return 1

    imprimir_resumen(reporte)
    if args.dry_run:
        imprimir_tabla(reporte.todos)
    imprimir_fallidos(reporte.fallidos)
    print(f"Informe: {reporte_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
