"""Contanet de prueba (`contanet_test_v0`), no formato oficial de SUNAT."""

from app.ingestion.parser import LayoutImporter


class ContanetImporter(LayoutImporter):
    def __init__(self) -> None:
        super().__init__("contanet_test_v0")
