"""Modelo normalizado de comprobante para importacion."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NormalizedComprobante(BaseModel):
    """Fila normalizada al esquema `comprobante`; no valida reglas tributarias."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    empresa_id: UUID | None = None
    anio_mes: str | None = None
    origen: str | None = None
    libro: str = "C"
    tipo_cp: str = "01"
    serie: str | None = None
    numero: str | None = None
    fecha_emision: date | None = None
    ruc_contraparte: str | None = None
    moneda: str = "PEN"
    tipo_cambio: Decimal | None = None
    base_gravada: Decimal | None = None
    base_no_gravada: Decimal | None = None
    igv: Decimal | None = None
    isc: Decimal | None = None
    total: Decimal | None = None
    detraccion: Decimal | None = None
    carga_id: UUID | None = None
    linea_origen: int | None = None
    clave_cruce: str = Field(min_length=1)
    extra: dict[str, Any] | None = None
