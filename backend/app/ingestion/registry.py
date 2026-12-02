"""Registro de importers por tipo de carga."""

from __future__ import annotations

from app.ingestion.importer import Importer

IMPORTERS: dict[str, Importer] = {}


def register_importer(tipo: str, importer: Importer) -> None:
    IMPORTERS[tipo] = importer


def get_importer(tipo: str) -> Importer:
    importer = IMPORTERS.get(tipo)
    if importer is None:
        raise ValueError(f"No hay Importer registrado para tipo={tipo}")
    return importer


def unregister_importer(tipo: str) -> None:
    IMPORTERS.pop(tipo, None)
