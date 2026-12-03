"""SIRE RVIE de prueba (`rvie_test_v0`), no formato oficial de SUNAT."""

from app.ingestion.parser import LayoutImporter


class SIRE_RVIEImporter(LayoutImporter):
    def __init__(self) -> None:
        super().__init__("rvie_test_v0")
