"""Lectura determinista del tipo de cambio oficial publicado por SUNAT.

El portal de SUNAT hidrata el tipo de cambio del día desde un archivo oficial
legible: ``a/txt/tipoCambio.txt`` con el formato ``dd/mm/yyyy|compra|venta|``.
Se lee ese archivo en vez de ejecutar JavaScript, igual que se hace con
``a/txt/vencimientos.txt`` para el cronograma.

Reglas no negociables:

- Los montos salen de la fuente oficial; nunca se recuerdan ni se estiman.
- Si la fecha pedida no es la fecha publicada, se dice con claridad y se da el
  enlace oficial; no se inventa el histórico.
- El resultado se entrega como ``Fuente web · no verificada``: la fuente es el
  portal oficial, pero el dato no pasa por el proceso de verificación humana.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from app.rag.validate import normalizar

URL_TIPO_CAMBIO = "https://www.sunat.gob.pe/a/txt/tipoCambio.txt"
URL_PORTAL_SUNAT = "https://www.sunat.gob.pe/"
URL_CONSULTA_OFICIAL = (
    "https://e-consulta.sunat.gob.pe/cl-at-ittipcam/tcS01Alias"
)

ETIQUETA_FUENTE = "Fuente web · no verificada"

MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "setiembre", "octubre", "noviembre", "diciembre",
)


@dataclass(frozen=True)
class ResultadoTipoCambio:
    respuesta: str
    url: str
    titulo: str
    cita_textual: str
    fecha_publicada: date | None
    compra: Decimal | None
    venta: Decimal | None
    fecha_solicitada: date
    abstencion: bool
    motivo_abstencion: str | None


def es_consulta_tipo_cambio(pregunta: str) -> bool:
    """Detecta la intención de consultar el tipo de cambio oficial."""
    texto = normalizar(pregunta)
    if not ("tipo de cambio" in texto or "tipos de cambio" in texto):
        return False
    # «tipo de cambio de un cheque» es el tipo de cheque, no la cotización.
    if any(termino in texto for termino in ("cheque", "forma de pago")):
        return False
    return True


def _formatear_fecha(valor: date) -> str:
    return f"{valor.day} de {MESES[valor.month - 1]} de {valor.year}"


def dia_mencionado(texto: str) -> int | None:
    """Extrae el día del mes pedido («día 13», «13 de diciembre»)."""
    coincidencia = re.search(r"(?<!\d)(\d{1,2})(?!\d)", texto)
    if not coincidencia:
        return None
    dia = int(coincidencia.group(1))
    return dia if 1 <= dia <= 31 else None


def fecha_solicitada(pregunta: str, fecha_referencia: date) -> date:
    """Fecha pedida en la consulta; por defecto, la fecha de referencia."""
    texto = normalizar(pregunta)
    if "ayer" in texto:
        return fecha_referencia - timedelta(days=1)
    if "antier" in texto:
        return fecha_referencia - timedelta(days=2)
    if "hoy" in texto or "actual" in texto or "de hoy" in texto:
        return fecha_referencia

    dia = dia_mencionado(texto)
    if dia is None:
        return fecha_referencia

    mes: int | None = None
    for indice, nombre in enumerate(MESES, 1):
        if re.search(rf"\b{nombre}\b", texto):
            mes = indice
            break
    if mes is None:
        return fecha_referencia

    anio_mencionado = re.search(r"\b(20\d{2})\b", texto)
    anio = (
        int(anio_mencionado.group(1))
        if anio_mencionado
        else fecha_referencia.year
    )
    if anio_mencionado is None and mes > fecha_referencia.month:
        anio = anio - 1
    try:
        return date(anio, mes, dia)
    except ValueError:
        return fecha_referencia


def parsear_tipo_cambio(texto: str) -> tuple[date, Decimal, Decimal]:
    """Interpreta ``dd/mm/yyyy|compra|venta|`` publicado por SUNAT."""
    lineas = [linea.strip() for linea in texto.splitlines() if linea.strip()]
    if not lineas:
        raise ValueError("El archivo de tipo de cambio está vacío.")
    partes = [parte.strip() for parte in lineas[0].split("|")]
    if len(partes) < 3:
        raise ValueError("Línea de tipo de cambio incompleta.")
    dia, mes, anio = (int(valor) for valor in partes[0].split("/"))
    try:
        compra = Decimal(partes[1])
        venta = Decimal(partes[2])
    except InvalidOperation as exc:
        raise ValueError("Montos de tipo de cambio inválidos.") from exc
    return date(anio, mes, dia), compra, venta


def _texto_exacto(fecha: date, compra: Decimal, venta: Decimal) -> str:
    return (
        f"Tipo de cambio oficial de SUNAT al {fecha.day:02d}/"
        f"{fecha.month:02d}/{fecha.year}: compra S/ {compra}, venta S/ {venta}."
    )


def _respuesta_solicitada(
    fecha_pedida: date,
    fecha_publicada: date,
    compra: Decimal,
    venta: Decimal,
) -> tuple[str, str]:
    """Redacta la respuesta según coincida o no la fecha pedida."""
    valores = (
        f"compra S/ {compra} y venta S/ {venta} "
        f"({_texto_exacto(fecha_publicada, compra, venta)})"
    )
    if fecha_pedida == fecha_publicada:
        return (
            "El tipo de cambio oficial publicado por SUNAT para "
            f"{_formatear_fecha(fecha_pedida)} es: {valores}.\n"
            f"Fuente: {URL_TIPO_CAMBIO}\n"
            f"{ETIQUETA_FUENTE}: el portal oficial solo expone la última "
            "publicación; verifícala antes de usarla.",
            valores,
        )
    if fecha_pedida > fecha_publicada:
        return (
            f"A la fecha de hoy no hay una publicación de tipo de cambio para "
            f"{_formatear_fecha(fecha_pedida)}; la última publicada es la del "
            f"{_formatear_fecha(fecha_publicada)}: {valores}.\n"
            "Si consultabas el histórico de una fecha anterior, verifícalo en la "
            f"consulta oficial de SUNAT: {URL_CONSULTA_OFICIAL}\n"
            f"{ETIQUETA_FUENTE}.",
            valores,
        )
    return (
        f"El archivo oficial que usa el portal de SUNAT solo expone la última "
        f"publicación, la del {_formatear_fecha(fecha_publicada)}: {valores}. "
        f"No puedo confirmar el valor de {_formatear_fecha(fecha_pedida)} con "
        "esa fuente; verifícalo en la consulta oficial de SUNAT: "
        f"{URL_CONSULTA_OFICIAL}\n"
        f"{ETIQUETA_FUENTE}.",
        valores,
    )


async def responder_tipo_cambio(
    pregunta: str,
    fecha_referencia: date,
    *,
    fetch_texto=None,
) -> ResultadoTipoCambio:
    """Responde con el monto publicado por SUNAT; sin LLM y sin inventar."""
    fecha_pedida = fecha_solicitada(pregunta, fecha_referencia)
    if fetch_texto is None:
        fetch_texto = _fetch_texto
    try:
        texto = await fetch_texto(URL_TIPO_CAMBIO)
    except Exception:
        texto = None
    if not texto:
        return ResultadoTipoCambio(
            respuesta=(
                "No se pudo leer el tipo de cambio oficial en el portal de "
                f"SUNAT; verifícalo en {URL_CONSULTA_OFICIAL}. No se inventó "
                "ningún monto."
            ),
            url=URL_CONSULTA_OFICIAL,
            titulo="SUNAT - Consulta de tipo de cambio",
            cita_textual="No se obtuvo el archivo oficial de tipo de cambio.",
            fecha_publicada=None,
            compra=None,
            venta=None,
            fecha_solicitada=fecha_pedida,
            abstencion=True,
            motivo_abstencion="TIPO_CAMBIO_NO_DISPONIBLE",
        )
    try:
        fecha_publicada, compra, venta = parsear_tipo_cambio(texto)
    except ValueError:
        return ResultadoTipoCambio(
            respuesta=(
                "El archivo oficial de tipo de cambio de SUNAT no se pudo "
                f"interpretar; verifícalo en {URL_CONSULTA_OFICIAL}. No se "
                "inventó ningún monto."
            ),
            url=URL_CONSULTA_OFICIAL,
            titulo="SUNAT - Consulta de tipo de cambio",
            cita_textual="Archivo oficial de tipo de cambio ilegible.",
            fecha_publicada=None,
            compra=None,
            venta=None,
            fecha_solicitada=fecha_pedida,
            abstencion=True,
            motivo_abstencion="TIPO_CAMBIO_NO_DISPONIBLE",
        )

    respuesta, valores = _respuesta_solicitada(
        fecha_pedida, fecha_publicada, compra, venta
    )
    return ResultadoTipoCambio(
        respuesta=respuesta,
        url=URL_TIPO_CAMBIO,
        titulo="SUNAT - Tipo de cambio oficial",
        cita_textual=valores,
        fecha_publicada=fecha_publicada,
        compra=compra,
        venta=venta,
        fecha_solicitada=fecha_pedida,
        abstencion=False,
        motivo_abstencion=None,
    )


async def _fetch_texto(url: str) -> str | None:
    """Descarga el archivo oficial; solo dominios permitidos."""
    import httpx

    from app.rag.web import _dns_publico, _url_permitida

    if not _url_permitida(url):
        return None
    host = url.split("/")[2]
    if not await _dns_publico(host):
        return None
    try:
        async with httpx.AsyncClient(
            timeout=10.0, follow_redirects=False
        ) as cliente:
            respuesta = await cliente.get(url)
    except httpx.HTTPError:
        return None
    if respuesta.status_code != 200:
        return None
    return respuesta.text
