"""Importers reales registrados por defecto en el worker.

T2.4b no anade parsers; sin muestra no se inventa formato. No se registra `FakeImporter`.
"""

from __future__ import annotations

from app.ingestion.importer import Importer

REAL_IMPORTERS: dict[str, Importer] = {}
