"""Lectura determinista del cronograma vigente de SUNAT.

La fuente principal es el bloque «Vencimientos del periodo» de la portada de
SUNAT. Ese bloque se hidrata desde ``a/txt/vencimientos.txt``; se lee el mismo
archivo oficial en vez de ejecutar JavaScript. Si falla, se busca la página de
cronogramas y, como último recurso, se construye la URL del año en curso. Nunca
se usan fechas recordadas ni tablas de otro período sin avisar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from typing import Awaitable, Callable
from urllib.parse import urlsplit

from app.rag.tipocambio import dia_mencionado
from app.rag.validate import normalizar

URL_HOME_SUNAT = "https://www.sunat.gob.pe/"
URL_VENCIMIENTOS_MENSUAL = "https://www.sunat.gob.pe/a/txt/vencimientos.txt"
URL_VENCIMIENTOS_ATRASO = (
    "https://www.sunat.gob.pe/a/txt/vencimientosRegistrosElectronicos.txt"
)
# Páginas oficiales para el escenario «se me olvidó declarar»: la multa, los
# intereses y las rebajas se leen allí; este módulo no fija tasas ni montos.
URL_INFRACCIONES_DECLARACION = (
    "https://orientacion.sunat.gob.pe/infracciones-y-sanciones-vinculadas-con-"
    "la-declaracion-y-pago-empresas"
)
URL_TIM = "https://www.sunat.gob.pe/indicestasas/tim.html"
URL_GRADUALIDAD = (
    "https://emprender.sunat.gob.pe/acciones-sunat/facultad-sancionadora/"
    "regimen-gradualidad"
)
ETIQUETA_FUENTE = "Fuente web · no verificada"
MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "setiembre", "octubre", "noviembre", "diciembre",
)
MESES_ABREV = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "set": 9, "sep": 9, "oct": 10, "nov": 11,
    "dic": 12,
}
ETIQUETAS = (
    "0",
    "1",
    "2 y 3",
    "4 y 5",
    "6 y 7",
    "8 y 9",
    "Buenos contribuyentes y UESP",
)
DIGITOS_POR_CELDA: tuple[tuple[int, ...] | None, ...] = (
    (0,),
    (1,),
    (2, 3),
    (4, 5),
    (6, 7),
    (8, 9),
    None,
)


@dataclass(frozen=True)
class Vencimiento:
    etiqueta: str
    digitos: tuple[int, ...] | None
    fecha: date


@dataclass(frozen=True)
class TablaVencimientos:
    tipo: str
    periodo: date
    vencimientos: tuple[Vencimiento, ...]
    url: str
    fecha_fuente: date
    descripcion_fuente: str


@dataclass(frozen=True)
class ResultadoCronograma:
    respuesta: str
    url: str
    titulo: str
    cita_textual: str
    abstencion: bool
    motivo_abstencion: str | None


def _mes_anterior(fecha: date, meses_atras: int = 1) -> date:
    indice = fecha.year * 12 + (fecha.month - 1) - meses_atras
    return date(indice // 12, indice % 12 + 1, 1)


def _mes_mencionado(texto: str) -> int | None:
    normalizado = normalizar(texto)
    for indice, nombre in enumerate(MESES, 1):
        if re.search(rf"\b{nombre}\b", normalizado):
            return indice
    for abreviatura, indice in MESES_ABREV.items():
        if re.search(rf"\b{abreviatura}\b", normalizado):
            return indice
    return None


def _anio_mencionado(texto: str) -> int | None:
    coincidencia = re.search(r"\b(20\d{2})\b", texto)
    return int(coincidencia.group(1)) if coincidencia else None


def periodo_esperado(pregunta: str, fecha_referencia: date) -> date:
    """Período tributario que corresponde a la consulta.

    «Este mes» se refiere al período del mes anterior: en diciembre de 2026,
    noviembre de 2026, tal como se acordó para el caso Excel.
    """
    texto = normalizar(pregunta)
    if any(frase in texto for frase in ("mes pasado", "mes anterior")):
        return _mes_anterior(fecha_referencia, 2)
    if any(
        frase in texto
        for frase in (
            "este mes",
            "mes actual",
            "periodo actual",
            "periodo tributario actual",
            "periodo vigente",
        )
    ):
        return _mes_anterior(fecha_referencia, 1)

    mes = _mes_mencionado(pregunta)
    anio = _anio_mencionado(pregunta)
    if mes is None:
        return _mes_anterior(fecha_referencia, 1)
    if anio is not None:
        return date(anio, mes, 1)
    anio = fecha_referencia.year if mes <= fecha_referencia.month else fecha_referencia.year - 1
    return date(anio, mes, 1)


def tipo_tabla(pregunta: str) -> str:
    texto = normalizar(pregunta)
    if any(
        termino in texto
        for termino in (
            "atraso",
            "registros electronicos",
            "registro electronico",
            "libro de registros",
        )
    ):
        return "atraso_registros"
    return "mensual"


def es_consulta_cronograma_directa(pregunta: str) -> bool:
    texto = normalizar(pregunta)
    if any(
        frase in texto
        for frase in (
            "que es el cronograma",
            "que significa",
            "explica",
            "para que sirve",
            # Otros cronogramas (renta anual, etc.) no usan la tabla mensual.
            "renta anual",
            "declaracion anual",
            "dj anual",
            "formulario 709",
            "formulario ndeg 709",
        )
    ):
        return False
    if any(
        termino in texto
        for termino in (
            "cronograma",
            "calendario de vencimientos",
            "vencimientos del periodo",
            "vencimientos mensuales",
        )
    ):
        return True
    tema_fecha = any(
        termino in texto
        for termino in (
            "vencimiento", "vence", "plazo", "declarar", "presentar", "pagar"
        )
    )
    tema_ruc = "ruc" in texto or any(
        re.search(rf"\b{digito}\b", texto) for digito in "0123456789"
    )
    tema_mes = (
        any(termino in texto for termino in ("este mes", "mes actual"))
        or _mes_mencionado(pregunta) is not None
    )
    return tema_fecha and tema_ruc and tema_mes


def _periodo_de_linea(linea: str) -> date:
    partes = [parte.strip() for parte in linea.split("|")]
    if len(partes) < 3 or partes[0] != "1":
        raise ValueError("La primera línea no declara el período.")
    anio, mes = int(partes[1]), int(partes[2])
    return date(anio, mes, 1)


def parsear_vencimientos(
    texto: str,
    *,
    tipo: str,
    url: str,
    fecha_fuente: date,
    descripcion_fuente: str = "bloque «Vencimientos del periodo» de SUNAT",
) -> TablaVencimientos:
    """Interpreta el formato ``tipo|día|mes|`` publicado por SUNAT."""
    lineas = [linea.strip() for linea in texto.splitlines() if linea.strip()]
    if not lineas:
        raise ValueError("La tabla de vencimientos está vacía.")
    periodo = _periodo_de_linea(lineas[0])
    vencimientos: list[Vencimiento] = []
    for indice, linea in enumerate(lineas[1:]):
        if indice >= len(ETIQUETAS):
            break
        partes = [parte.strip() for parte in linea.split("|")]
        if len(partes) < 3:
            raise ValueError("Línea de vencimiento incompleta.")
        dia, mes = int(partes[1]), int(partes[2])
        anio = periodo.year + (1 if mes < periodo.month else 0)
        try:
            fecha = date(anio, mes, dia)
        except ValueError as exc:
            raise ValueError("Fecha de vencimiento inválida.") from exc
        vencimientos.append(
            Vencimiento(
                etiqueta=ETIQUETAS[indice],
                digitos=DIGITOS_POR_CELDA[indice],
                fecha=fecha,
            )
        )
    if not vencimientos:
        raise ValueError("La tabla no contiene vencimientos.")
    return TablaVencimientos(
        tipo=tipo,
        periodo=periodo,
        vencimientos=tuple(vencimientos),
        url=url,
        fecha_fuente=fecha_fuente,
        descripcion_fuente=descripcion_fuente,
    )


def _formatear_fecha(fecha: date) -> str:
    return f"{fecha.day} de {MESES[fecha.month - 1]} de {fecha.year}"


def _formatear_periodo(periodo: date) -> str:
    return f"{MESES[periodo.month - 1]} de {periodo.year}"


def _digitos_solicitados(pregunta: str) -> tuple[list[int], bool]:
    texto = normalizar(pregunta)
    incluir_buc = any(
        termino in texto for termino in ("buenos contribuyentes", "uesp")
    )
    digitos = sorted(
        {
            int(coincidencia)
            for coincidencia in re.findall(r"(?<!\d)([0-9])(?!\d)", texto)
        }
    )
    return digitos, incluir_buc


def _grupo_para_digito(digito: int) -> int | None:
    for indice, grupo in enumerate(DIGITOS_POR_CELDA):
        if grupo is not None and digito in grupo:
            return indice
    return None


def _lineas_vencimientos(
    tabla: TablaVencimientos, pregunta: str
) -> list[str]:
    digitos, incluir_buc = _digitos_solicitados(pregunta)
    seleccionados: list[int] = []
    if digitos:
        for digito in digitos:
            grupo = _grupo_para_digito(digito)
            if grupo is not None and grupo not in seleccionados:
                seleccionados.append(grupo)
    else:
        seleccionados = list(range(len(tabla.vencimientos)))
    if incluir_buc and len(tabla.vencimientos) > 6 and 6 not in seleccionados:
        seleccionados.append(6)

    lineas: list[str] = []
    for indice in seleccionados:
        if indice >= len(tabla.vencimientos):
            continue
        vencimiento = tabla.vencimientos[indice]
        if vencimiento.digitos is None:
            etiqueta = "Buenos contribuyentes y UESP"
        elif len(vencimiento.digitos) == 1:
            etiqueta = f"RUC terminado en {vencimiento.digitos[0]}"
        else:
            etiqueta = (
                f"RUC terminado en {vencimiento.digitos[0]} o "
                f"{vencimiento.digitos[1]} (grupo «{vencimiento.etiqueta}»)"
            )
        lineas.append(f"- {etiqueta}: {_formatear_fecha(vencimiento.fecha)}")
    if not lineas:
        lineas.append("- La fuente no trae una fecha para el grupo solicitado.")
    if incluir_buc:
        lineas.append(
            "- «Buenos contribuyentes y UESP» no se puede decidir solo con el "
            "RUC; si el contribuyente no pertenece a esa condición, corresponde "
            "otra fecha."
        )
    return lineas


def _texto_coincide(
    tabla: TablaVencimientos,
    pregunta: str,
    fecha_referencia: date,
) -> str:
    periodo = _formatear_periodo(tabla.periodo)
    if tabla.tipo == "atraso_registros":
        titulo_tabla = "Cronograma de atraso de registros electrónicos"
    else:
        titulo_tabla = "Cronograma de obligaciones mensuales"
    lineas = [
        f"Período tributario de la tabla: {periodo}.",
        (
            f"Fuente: {tabla.descripcion_fuente}, consultado el "
            f"{_formatear_fecha(tabla.fecha_fuente)} ({tabla.url})."
        ),
        f"{titulo_tabla}:",
        *_lineas_vencimientos(tabla, pregunta),
    ]
    texto_pregunta = normalizar(pregunta)
    if any(
        frase in texto_pregunta
        for frase in ("este mes", "mes actual", "periodo actual")
    ):
        lineas.append(
            f"«Este mes» ({_formatear_periodo(fecha_referencia)}) corresponde al "
            f"período tributario de {periodo}."
        )
    if tabla.tipo == "mensual" and not any(
        termino in texto_pregunta
        for termino in ("atraso", "registros electronicos", "registro electronico")
    ):
        lineas.append(
            "Si la consulta se refería al cronograma de atraso de registros "
            "electrónicos, indícalo: es una tabla distinta y tiene otras fechas."
        )
    lineas.append(
        "La tabla no sustituye la revisión humana ni una verificación oficial "
        "del caso concreto."
    )
    return "\n".join(lineas)


def _texto_periodo_no_coincide(
    tabla: TablaVencimientos, esperado: date
) -> str:
    return "\n".join(
        [
            (
                "La fuente oficial de SUNAT muestra el período tributario "
                f"{_formatear_periodo(tabla.periodo)}, pero la consulta "
                f"corresponde a {_formatear_periodo(esperado)}."
            ),
            (
                "No usaré esas fechas porque no coinciden. Revisa el bloque "
                "«Vencimientos del periodo» en la portada de SUNAT: "
                f"{tabla.url}"
            ),
        ]
    )


def _texto_sin_fuente(esperado: date, url: str) -> str:
    return "\n".join(
        [
            (
                "No pude obtener el cronograma oficial vigente de SUNAT para "
                f"{_formatear_periodo(esperado)}."
            ),
            (
                "No inventaré fechas. Revisa el cronograma publicado en "
                f"{url} antes de declarar."
            ),
        ]
    )


def url_cronograma_anual(fecha_referencia: date) -> str:
    """Último recurso: URL del año en curso, nunca un año fijo."""
    anio = fecha_referencia.year
    return (
        "https://www.sunat.gob.pe/orientacion/cronogramas/"
        f"{anio}/cObligacionMensual{anio}.html"
    )


async def _fetch_texto(url: str) -> str | None:
    try:
        from app.rag.web import _descargar_completo

        texto, _enlaces, _final = await _descargar_completo(
            url, "SUNAT - Vencimientos"
        )
        return texto
    except Exception:
        return None


async def _fetch_html(url: str) -> str | None:
    from app.rag.discover import _fetch_html as fetch_html

    return await fetch_html(url)


class _TablaHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tablas: list[list[list[str]]] = []
        self._tabla: list[list[str]] | None = None
        self._fila: list[str] | None = None
        self._celda: list[str] | None = None

    def handle_starttag(self, tag: str, _attrs) -> None:
        tag = tag.lower()
        if tag == "table":
            self._tabla = []
        elif tag == "tr" and self._tabla is not None:
            self._fila = []
        elif tag in {"td", "th"} and self._fila is not None:
            self._celda = []
        elif tag == "br" and self._celda is not None:
            self._celda.append(" ")

    def handle_data(self, data: str) -> None:
        if self._celda is not None:
            self._celda.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"td", "th"} and self._celda is not None and self._fila is not None:
            self._fila.append(re.sub(r"\s+", " ", " ".join(self._celda)).strip())
            self._celda = None
        elif tag == "tr" and self._fila is not None and self._tabla is not None:
            if any(self._fila):
                self._tabla.append(self._fila)
            self._fila = None
        elif tag == "table" and self._tabla is not None:
            self.tablas.append(self._tabla)
            self._tabla = None


def _fila_periodo(celda: str) -> date | None:
    normalizado = normalizar(celda)
    coincidencia = re.search(
        r"\b(ene|feb|mar|abr|may|jun|jul|ago|set|sep|oct|nov|dic)"
        r"[\s\-/]+(20\d{2})\b",
        normalizado,
    )
    if not coincidencia:
        return None
    mes = MESES_ABREV.get(coincidencia.group(1))
    if not mes:
        return None
    return date(int(coincidencia.group(2)), mes, 1)


def _fecha_celda(celda: str, periodo: date) -> date | None:
    normalizado = normalizar(celda)
    coincidencia = re.search(
        r"\b(\d{1,2})(?:\s*de)?\s*"
        r"(ene|feb|mar|abr|may|jun|jul|ago|set|sep|oct|nov|dic)"
        r"(?:\s*(20\d{2}))?\b",
        normalizado,
    )
    if not coincidencia:
        coincidencia_numerica = re.search(
            r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b", normalizado
        )
        if not coincidencia_numerica:
            return None
        try:
            return date(
                int(coincidencia_numerica.group(3)),
                int(coincidencia_numerica.group(2)),
                int(coincidencia_numerica.group(1)),
            )
        except ValueError:
            return None
    dia = int(coincidencia.group(1))
    mes = MESES_ABREV.get(coincidencia.group(2))
    if not mes:
        return None
    anio = int(coincidencia.group(3)) if coincidencia.group(3) else periodo.year
    if not coincidencia.group(3) and mes < periodo.month:
        anio += 1
    try:
        return date(anio, mes, dia)
    except ValueError:
        return None


def parsear_tabla_html(
    html: str,
    *,
    tipo: str,
    url: str,
    fecha_fuente: date,
    periodo_preferido: date | None = None,
    descripcion_fuente: str = "cronograma oficial de SUNAT",
) -> TablaVencimientos | None:
    """Extrae una fila de período de una tabla HTML de cronogramas."""
    parser = _TablaHTML()
    try:
        parser.feed(html)
    except Exception:
        return None
    for tabla in parser.tablas:
        for fila in tabla:
            if not fila:
                continue
            periodo = _fila_periodo(fila[0])
            if periodo is None:
                continue
            if periodo_preferido is not None and periodo != periodo_preferido:
                continue
            vencimientos: list[Vencimiento] = []
            for indice, celda in enumerate(fila[1 : 1 + len(ETIQUETAS)]):
                fecha = _fecha_celda(celda, periodo)
                if fecha is None:
                    continue
                vencimientos.append(
                    Vencimiento(
                        etiqueta=ETIQUETAS[indice],
                        digitos=DIGITOS_POR_CELDA[indice],
                        fecha=fecha,
                    )
                )
            if vencimientos:
                return TablaVencimientos(
                    tipo=tipo,
                    periodo=periodo,
                    vencimientos=tuple(vencimientos),
                    url=url,
                    fecha_fuente=fecha_fuente,
                    descripcion_fuente=descripcion_fuente,
                )
    return None


async def _paginas_cronograma(fecha_referencia: date) -> list[str]:
    urls: list[str] = []
    try:
        from app.rag.discover import buscar_secciones, obtener_secciones

        secciones = await obtener_secciones()
        for _puntuacion, seccion in buscar_secciones(
            "cronograma de obligaciones mensuales", secciones, maximo=5, umbral=1.0
        ):
            if "cronograma" in normalizar(f"{seccion.titulo} {seccion.url}"):
                urls.append(seccion.url)
    except Exception:
        pass
    urls.append(url_cronograma_anual(fecha_referencia))
    vistos: set[str] = set()
    return [url for url in urls if url and not (url in vistos or vistos.add(url))]


async def obtener_tabla(
    pregunta: str,
    fecha_referencia: date,
    *,
    fecha_fuente: date | None = None,
    fetch_texto: Callable[[str], Awaitable[str | None]] | None = None,
    fetch_html: Callable[[str], Awaitable[str | None]] | None = None,
    paginas: Callable[[date], Awaitable[list[str]]] | None = None,
) -> TablaVencimientos | None:
    """Obtiene la tabla vigente; prioriza el bloque de la portada de SUNAT."""
    tipo = tipo_tabla(pregunta)
    fuente = fecha_fuente or date.today()
    fetch_texto = fetch_texto or _fetch_texto
    fetch_html = fetch_html or _fetch_html
    url_txt = (
        URL_VENCIMIENTOS_ATRASO if tipo == "atraso_registros" else URL_VENCIMIENTOS_MENSUAL
    )
    descripcion = (
        "bloque «Vencimientos del periodo» de la portada de SUNAT"
        if tipo == "mensual"
        else "bloque de atraso de registros electrónicos de SUNAT"
    )
    try:
        texto = await fetch_texto(url_txt)
        if texto:
            return parsear_vencimientos(
                texto,
                tipo=tipo,
                url=URL_HOME_SUNAT,
                fecha_fuente=fuente,
                descripcion_fuente=descripcion,
            )
    except (ValueError, TypeError):
        pass

    esperado = periodo_esperado(pregunta, fecha_referencia)
    paginas = paginas or _paginas_cronograma
    try:
        urls = await paginas(fecha_referencia)
    except Exception:
        urls = []
    for url in urls:
        try:
            html = await fetch_html(url)
        except Exception:
            html = None
        if not html:
            continue
        tabla = parsear_tabla_html(
            html,
            tipo=tipo,
            url=url,
            fecha_fuente=fuente,
            periodo_preferido=esperado,
            descripcion_fuente="cronograma oficial de SUNAT",
        )
        if tabla is not None:
            return tabla
    return None


async def responder_cronograma(
    pregunta: str,
    fecha_referencia: date,
    *,
    fecha_fuente: date | None = None,
    fetch_texto: Callable[[str], Awaitable[str | None]] | None = None,
    fetch_html: Callable[[str], Awaitable[str | None]] | None = None,
    paginas: Callable[[date], Awaitable[list[str]]] | None = None,
) -> ResultadoCronograma:
    """Respuesta determinista; no llama al LLM ni inventa fechas."""
    esperado = periodo_esperado(pregunta, fecha_referencia)
    tabla = await obtener_tabla(
        pregunta,
        fecha_referencia,
        fecha_fuente=fecha_fuente,
        fetch_texto=fetch_texto,
        fetch_html=fetch_html,
        paginas=paginas,
    )
    if tabla is None:
        url = url_cronograma_anual(fecha_referencia)
        return ResultadoCronograma(
            respuesta=_texto_sin_fuente(esperado, url),
            url=url,
            titulo="SUNAT - Cronograma de vencimientos",
            cita_textual=(
                "No se obtuvo una tabla oficial para "
                f"{_formatear_periodo(esperado)}."
            ),
            abstencion=True,
            motivo_abstencion="CRONOGRAMA_NO_DISPONIBLE",
        )
    if tabla.periodo != esperado:
        return ResultadoCronograma(
            respuesta=_texto_periodo_no_coincide(tabla, esperado),
            url=tabla.url,
            titulo="SUNAT - Vencimientos del periodo",
            cita_textual=(
                f"La fuente muestra el período {_formatear_periodo(tabla.periodo)}; "
                f"la consulta pide {_formatear_periodo(esperado)}."
            ),
            abstencion=True,
            motivo_abstencion="PERIODO_NO_COINCIDE",
        )
    return ResultadoCronograma(
        respuesta=_texto_coincide(tabla, pregunta, fecha_referencia),
        url=tabla.url,
        titulo="SUNAT - Vencimientos del periodo",
        cita_textual="Vencimientos del periodo "
        + _formatear_periodo(tabla.periodo)
        + ": "
        + "; ".join(
            f"{vencimiento.etiqueta}: {_formatear_fecha(vencimiento.fecha)}"
            for vencimiento in tabla.vencimientos
        ),
        abstencion=False,
        motivo_abstencion=None,
    )


def _url_permitida_cronograma(url: str) -> bool:
    """Comprobación local mínima para las URLs construidas por este módulo."""
    partes = urlsplit(url)
    return (
        partes.scheme == "https"
        and (partes.hostname or "").endswith("sunat.gob.pe")
        and not partes.fragment
    )


def es_consulta_vencimiento_omitido(pregunta: str) -> bool:
    """Detecta el escenario «se me olvidó declarar» con su fecha.

    Es una pregunta de escenario, no de tabla: no busca «cronograma» ni
    «vencimiento» como palabras clave, pero sí tiene una fecha y una
    obligación incumplida.
    """
    texto = normalizar(pregunta)
    olvido = any(
        termino in texto
        for termino in (
            "olvid",
            "extempor",
            "no declar",
            "no presente",
            "no presenta",
            "no hice",
            "no he declarado",
            "se me paso",
            "me pase",
            "ya paso el",
        )
    )
    obligacion = any(
        termino in texto
        for termino in (
            "declar",
            "present",
            "pagar",
            "venc",
            "621",
            "617",
        )
    )
    return olvido and obligacion


def _etiqueta_grupo(vencimiento: Vencimiento) -> str:
    if vencimiento.digitos is None:
        return "Buenos contribuyentes y UESP"
    if len(vencimiento.digitos) == 1:
        return f"RUC terminado en {vencimiento.digitos[0]}"
    return (
        f"RUC terminado en {vencimiento.digitos[0]} o "
        f"{vencimiento.digitos[1]} (grupo «{vencimiento.etiqueta}»)"
    )


def _fecha_del_escenario(
    pregunta: str, tabla: TablaVencimientos
) -> tuple[int | None, date | None]:
    """Día y mes de referencia del escenario, con la tabla oficial como apoyo."""
    dia = dia_mencionado(normalizar(pregunta))
    mes = _mes_mencionado(pregunta)
    if mes is None:
        if not tabla.vencimientos:
            return dia, None
        # Sin mes explícito se toma el mes en que caen los vencimientos
        # publicados por SUNAT; así se dice en la respuesta.
        referencia = tabla.vencimientos[0].fecha
        return dia, date(referencia.year, referencia.month, 1)
    anio = _anio_mencionado(pregunta)
    if anio is None:
        anio = tabla.periodo.year + (1 if mes < tabla.periodo.month else 0)
    try:
        return dia, date(anio, mes, 1)
    except ValueError:
        return dia, None


def _texto_vencimiento_omitido(
    tabla: TablaVencimientos,
    pregunta: str,
    fecha_referencia: date,
) -> str:
    dia, mes_escenario = _fecha_del_escenario(pregunta, tabla)
    digitos, _incluir_buc = _digitos_solicitados(pregunta)
    grupos = [
        vencimiento
        for indice, vencimiento in enumerate(tabla.vencimientos)
        if not digitos or indice in {
            grupo
            for digito in digitos
            if (grupo := _grupo_para_digito(digito)) is not None
        }
    ]
    lineas: list[str] = []
    if dia is None:
        lineas.append(
            "No indicaste el día; dime el día y el último dígito de tu RUC para "
            "decirte si aún estás dentro del plazo."
        )
    lineas.append(
        f"Cronograma oficial vigente de SUNAT (período tributario de "
        f"{_formatear_periodo(tabla.periodo)}, fuente: {tabla.url}):"
    )
    for vencimiento in grupos:
        lineas.append(
            f"- {_etiqueta_grupo(vencimiento)}: vence el "
            f"{_formatear_fecha(vencimiento.fecha)}"
        )
    if dia is not None and mes_escenario is not None:
        try:
            fecha_escenario = date(mes_escenario.year, mes_escenario.month, dia)
        except ValueError:
            fecha_escenario = None
        if fecha_escenario is not None:
            lineas.append(
                f"Si el día {dia} corresponde a "
                f"{_formatear_periodo(mes_escenario)}:"
            )
            for vencimiento in grupos:
                if fecha_escenario <= vencimiento.fecha:
                    estado = (
                        "aún estás dentro del plazo; el vencimiento de tu grupo "
                        f"es el {_formatear_fecha(vencimiento.fecha)}"
                    )
                else:
                    estado = (
                        "el plazo de tu grupo venció el "
                        f"{_formatear_fecha(vencimiento.fecha)}; la declaración "
                        "sería extemporánea"
                    )
                lineas.append(
                    f"- {_etiqueta_grupo(vencimiento)}: {estado}."
                )
            if not digitos:
                lineas.append(
                    "Dime el último dígito de tu RUC para confirmar el grupo "
                    "que te corresponde."
                )
    lineas.append(
        "Si la declaración ya está vencida, la multa y los intereses se "
        f"calculan según la página oficial de infracciones y sanciones ({URL_INFRACCIONES_DECLARACION}) "
        f"y la tasa vigente de interés moratorio ({URL_TIM}); las rebajas "
        f"dependen del régimen de gradualidad ({URL_GRADUALIDAD}). No se "
        "inventaron tasas ni montos."
    )
    lineas.append(
        f"{ETIQUETA_FUENTE}: revisa la tabla oficial antes de actuar; esta "
        "respuesta no sustituye la revisión humana del caso."
    )
    return "\n".join(lineas)


async def responder_vencimiento_omitido(
    pregunta: str,
    fecha_referencia: date,
    *,
    fecha_fuente: date | None = None,
    fetch_texto: Callable[[str], Awaitable[str | None]] | None = None,
    fetch_html: Callable[[str], Awaitable[str | None]] | None = None,
    paginas: Callable[[date], Awaitable[list[str]]] | None = None,
) -> ResultadoCronograma:
    """Responde el escenario de obligación vencida con el cronograma oficial."""
    tabla = await obtener_tabla(
        pregunta,
        fecha_referencia,
        fecha_fuente=fecha_fuente,
        fetch_texto=fetch_texto,
        fetch_html=fetch_html,
        paginas=paginas,
    )
    if tabla is None:
        return ResultadoCronograma(
            respuesta=(
                "No se pudo obtener el cronograma oficial vigente de SUNAT, así "
                "que no te puedo decir si aún estás a tiempo. Revisa la tabla "
                f"oficial ({URL_HOME_SUNAT}) y, si el plazo venció, la página de "
                f"infracciones y sanciones ({URL_INFRACCIONES_DECLARACION}). No "
                "se inventaron fechas ni tasas."
            ),
            url=URL_HOME_SUNAT,
            titulo="SUNAT - Vencimientos del periodo",
            cita_textual="No se obtuvo el cronograma oficial vigente.",
            abstencion=True,
            motivo_abstencion="CRONOGRAMA_NO_DISPONIBLE",
        )
    return ResultadoCronograma(
        respuesta=_texto_vencimiento_omitido(tabla, pregunta, fecha_referencia),
        url=tabla.url,
        titulo="SUNAT - Vencimientos del periodo",
        cita_textual=(
            "Vencimientos del periodo "
            + _formatear_periodo(tabla.periodo)
            + ": "
            + "; ".join(
                f"{vencimiento.etiqueta}: {_formatear_fecha(vencimiento.fecha)}"
                for vencimiento in tabla.vencimientos
            )
        ),
        abstencion=False,
        motivo_abstencion=None,
    )
