"""Importers reales registrados por defecto en el worker.

Layouts `*_test_v0` son para muestras ficticias; no son especificacion oficial SUNAT/Contanet.
"""

from __future__ import annotations

from app.ingestion.contanet import ContanetImporter
from app.ingestion.importer import Importer
from app.ingestion.sire_rce import SIRE_RCEImporter
from app.ingestion.sire_rvie import SIRE_RVIEImporter

REAL_IMPORTERS: dict[str, Importer] = {
    "RCE_TXT": SIRE_RCEImporter(),
    "RVIE_TXT": SIRE_RVIEImporter(),
    "CONTANET_XLSX": ContanetImporter(),
}
