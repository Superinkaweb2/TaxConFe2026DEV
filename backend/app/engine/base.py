"""Contratos puros del motor Nivel 1. Sin acceso a BD ni IA."""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

Severidad = Literal["roja", "ambar", "verde"]


class Comprobante(BaseModel):
    id: int | None = None
    empresa_id: Any | None = None
    anio_mes: str | None = None
    origen: str | None = None
    libro: str | None = None
    tipo_cp: str | None = None
    serie: str | None = None
    numero: str | None = None
    fecha_emision: Any | None = None
    ruc_contraparte: str | None = None
    moneda: str = "PEN"
    tipo_cambio: Any | None = None
    base_gravada: Any | None = None
    base_no_gravada: Any | None = None
    igv: Any | None = None
    isc: Any | None = None
    total: Any | None = None
    detraccion: Any | None = None
    carga_id: Any | None = None
    linea_origen: int | None = None
    clave_cruce: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)


class CargaUsada(BaseModel):
    id: Any
    tipo: str
    sha256: str
    storage_key: str
    creado_en: Any | None = None


class PadronRow(BaseModel):
    """Fila de `padron_sunat`; no interpreta reglas tributarias."""

    ruc: str
    razon_social: str | None = None
    estado: str | None = None
    condicion: str | None = None
    no_habido: bool | None = None
    ssco: bool | None = None


class Contexto(BaseModel):
    empresa_id: Any
    anio_mes: str
    comprobantes: list[Comprobante] = Field(default_factory=list)
    cargas_usadas: list[CargaUsada] = Field(default_factory=list)
    padron_cargado: bool = False
    padron: dict[str, PadronRow] = Field(default_factory=dict)
    tolerancia: Any = "0.01"
    app: dict[str, Any] = Field(default_factory=dict)


class AlertaDraft(BaseModel):
    regla_codigo: str
    regla_version: int
    clave: str
    severidad: Severidad
    detalle: dict[str, Any] = Field(default_factory=dict)


class Regla(Protocol):
    codigo: str
    version: int
    descripcion: str
    severidad_default: Severidad
    nivel: str
    requiere_padron: bool

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        ...
