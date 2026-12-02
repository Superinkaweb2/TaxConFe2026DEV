"""Interfaz de importadores. Nivel 1 no usa IA ni corrige datos."""

from __future__ import annotations

from typing import BinaryIO, Protocol

from app.ingestion.models import NormalizedComprobante


class Importer(Protocol):
    """`parse(file) -> filas normalizadas`; sin implementaciones reales todavia."""

    def parse(self, file: BinaryIO) -> list[NormalizedComprobante]:
        ...
