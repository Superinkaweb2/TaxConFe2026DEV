"""SIRE RCE de prueba (`rce_test_v0`), no formato oficial de SUNAT."""

from app.ingestion.parser import LayoutImporter


class SIRE_RCEImporter(LayoutImporter):
    def __init__(self) -> None:
        super().__init__("rce_test_v0")
