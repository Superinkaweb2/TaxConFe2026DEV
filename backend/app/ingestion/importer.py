"""Interfaz de importadores. Nivel 1 no usa IA ni corrige datos."""

from __future__ import annotations

from typing import BinaryIO, Protocol

from pydantic import BaseModel

from app.ingestion.models import NormalizedComprobante


class LineaInvalida(BaseModel):
    """Una linea no se inserta, pero no tumba la carga."""

    linea: int
    motivo: str
    raw: str | None = None


class ParseResult(list[NormalizedComprobante]):
    """Filas normalizadas + errores por linea; sigue siendo lista de filas."""

    def __init__(
        self,
        rows: list[NormalizedComprobante] | None = None,
        errores: list[LineaInvalida] | None = None,
    ) -> None:
        super().__init__(rows or [])
        self.errores: list[LineaInvalida] = errores or []


class Importer(Protocol):
    """`parse(file) -> filas normalizadas`; errores no propagan."""

    def parse(self, file: BinaryIO) -> ParseResult:
        ...
