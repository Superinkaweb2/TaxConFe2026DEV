"""FakeImporter solo para pruebas; no registra nada por defecto."""

from __future__ import annotations

from typing import BinaryIO

from app.ingestion.importer import ParseResult
from app.ingestion.models import NormalizedComprobante


class FakeImporter:
    """Devuelve una fila normalizada valida sin leer el formato real."""

    def parse(self, file: BinaryIO) -> ParseResult:
        return ParseResult(
            rows=[
                NormalizedComprobante(
                    libro="C",
                    tipo_cp="01",
                    clave_cruce="RUC|01|F001|1",
                    origen="RCE",
                    serie="F001",
                    numero="1",
                    ruc_contraparte="20000000001",
                    moneda="PEN",
                    base_gravada="100.00",
                    igv="18.00",
                    total="118.00",
                    extra={"fake": True},
                )
            ]
        )
