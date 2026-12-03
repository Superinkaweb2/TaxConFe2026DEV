"""Utilidades puras compartidas por las reglas de cruce de compras."""

from __future__ import annotations

import calendar
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable

from app.engine.base import Comprobante

ORIGENES_SIRE = frozenset({"RCE", "SIRE"})
ORIGENES_ERP = frozenset({"ERP", "CONTANET"})
CERO = Decimal("0.00")


def es_compra(comprobante: Comprobante) -> bool:
    """Solo compras; `libro` vacío se acepta para contextos de prueba."""
    libro = (comprobante.libro or "").strip().upper()
    return libro in ("", "C")


def compras(contexto) -> list[Comprobante]:
    return [comprobante for comprobante in contexto.comprobantes if es_compra(comprobante)]


def lado(comprobante: Comprobante) -> str | None:
    origen = (comprobante.origen or "").strip().upper()
    if origen in ORIGENES_SIRE:
        return "SIRE"
    if origen in ORIGENES_ERP:
        return "ERP"
    return None


def compras_de(contexto, lado_esperado: str) -> list[Comprobante]:
    return [comprobante for comprobante in compras(contexto) if lado(comprobante) == lado_esperado]


def agrupar_por_clave(comprobantes: Iterable[Comprobante]) -> dict[str, list[Comprobante]]:
    grupos: dict[str, list[Comprobante]] = {}
    for comprobante in comprobantes:
        clave = (comprobante.clave_cruce or "").strip()
        if not clave:
            continue
        grupos.setdefault(clave, []).append(comprobante)
    return grupos


def primero_por_clave(comprobantes: Iterable[Comprobante]) -> dict[str, Comprobante]:
    """Un representante por clave; los duplicados se reportan con COMP_DUPLICADO."""
    return {clave: filas[0] for clave, filas in agrupar_por_clave(comprobantes).items()}


def ids_detalle(comprobantes: Iterable[Comprobante]) -> dict[str, object]:
    """IDs de ambos lados para el detalle de la alerta."""
    filas = list(comprobantes)
    sire = next((fila for fila in filas if lado(fila) == "SIRE" and fila.id is not None), None)
    erp = next((fila for fila in filas if lado(fila) == "ERP" and fila.id is not None), None)
    return {
        "comprobante_sire_id": sire.id if sire is not None else None,
        "comprobante_erp_id": erp.id if erp is not None else None,
        "comprobante_ids": [fila.id for fila in filas if fila.id is not None],
    }


def decimal_o_cero(value: object) -> Decimal:
    if value is None or value == "":
        return CERO
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return CERO


def monto(value: object) -> str | None:
    if value is None or value == "":
        return None
    return str(decimal_o_cero(value))


def fecha_de(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def ultimo_dia_periodo(anio_mes: str) -> date | None:
    try:
        anio = int(str(anio_mes)[:4])
        mes = int(str(anio_mes)[4:6])
        return date(anio, mes, calendar.monthrange(anio, mes)[1])
    except (TypeError, ValueError):
        return None


def clave_comprobante(comprobante: Comprobante) -> str:
    """Clave estable por fila para alertas que no son por clave_cruce."""
    origen = (comprobante.origen or "SIN_ORIGEN").strip().upper()
    linea = comprobante.linea_origen if comprobante.linea_origen is not None else "sin_linea"
    return f"{origen}|{comprobante.clave_cruce}|{linea}"


def origen_normalizado(comprobante: Comprobante) -> str:
    return (comprobante.origen or "SIN_ORIGEN").strip().upper()


def comprobantes_por_ruc(contexto) -> dict[str, list[Comprobante]]:
    """Agrupa compras por RUC de contraparte; una alerta por RUC y regla."""
    grupos: dict[str, list[Comprobante]] = {}
    for comprobante in compras(contexto):
        ruc = (comprobante.ruc_contraparte or "").strip()
        if not ruc:
            continue
        grupos.setdefault(ruc, []).append(comprobante)
    return grupos


def detalle_padron(row) -> dict[str, object]:
    return {
        "ruc": row.ruc,
        "razon_social": row.razon_social,
        "estado": row.estado,
        "condicion": row.condicion,
        "no_habido": bool(row.no_habido),
        "ssco": bool(row.ssco),
    }
