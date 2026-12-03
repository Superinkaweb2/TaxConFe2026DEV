"""T2.5: parsers por layout declarativo YAML sobre fixtures ficticias."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook

from app.ingestion.contanet import ContanetImporter
from app.ingestion.sire_rce import SIRE_RCEImporter
from app.ingestion.sire_rvie import SIRE_RVIEImporter

FIXTURES = Path(__file__).resolve().parent / "fixtures"

RCE_TOTALS = (25, Decimal("37236.32"), Decimal("6702.56"), Decimal("43938.88"))
RVIE_TOTALS = (25, Decimal("47594.02"), Decimal("8566.94"), Decimal("56160.96"))
CONTANET_TOTALS = (25, Decimal("49791.47"), Decimal("8962.45"), Decimal("58753.92"))


def _sums(rows, field: str) -> Decimal:
    return sum((getattr(row, field) or Decimal("0") for row in rows), Decimal("0"))


def test_rce_test_v0_fixture_filas_totales_y_clave() -> None:
    with (FIXTURES / "compras_rce.txt").open("rb") as file:
        result = SIRE_RCEImporter().parse(file)

    assert result.errores == []
    assert len(result) == RCE_TOTALS[0]
    assert _sums(result, "base_gravada") == RCE_TOTALS[1]
    assert _sums(result, "igv") == RCE_TOTALS[2]
    assert _sums(result, "total") == RCE_TOTALS[3]

    row = result[0]
    assert row.origen == "RCE"
    assert row.libro == "C"
    assert row.tipo_cp == "01"
    assert row.serie == "F002"
    assert row.numero == "1001"  # sin ceros a la izquierda en la clave
    assert row.clave_cruce == "20601122334|01|F002|1001"
    assert row.fecha_emision is not None and row.fecha_emision.isoformat() == "2026-11-02"
    assert row.base_gravada == Decimal("999.69")
    assert row.igv == Decimal("179.94")
    assert row.total == Decimal("1179.63")
    assert abs((row.base_gravada or Decimal("0")) * Decimal("0.18") - (row.igv or Decimal("0"))) <= Decimal("0.02")


def test_rvie_test_v0_fixture_filas_totales_y_clave() -> None:
    with (FIXTURES / "ventas_rvie.txt").open("rb") as file:
        result = SIRE_RVIEImporter().parse(file)

    assert result.errores == []
    assert len(result) == RVIE_TOTALS[0]
    assert _sums(result, "base_gravada") == RVIE_TOTALS[1]
    assert _sums(result, "igv") == RVIE_TOTALS[2]
    assert _sums(result, "total") == RVIE_TOTALS[3]

    row = result[0]
    assert row.origen == "RVIE"
    assert row.libro == "V"
    assert row.clave_cruce == "20100112233|01|F001|1"
    assert row.base_gravada == Decimal("307.55")
    assert row.igv == Decimal("55.36")
    assert row.total == Decimal("362.91")


def test_contanet_test_v0_fixture_filas_totales_y_clave() -> None:
    with (FIXTURES / "compras_contanet.xlsx").open("rb") as file:
        result = ContanetImporter().parse(file)

    assert result.errores == []
    assert len(result) == CONTANET_TOTALS[0]
    assert _sums(result, "base_gravada") == CONTANET_TOTALS[1]
    assert _sums(result, "igv") == CONTANET_TOTALS[2]
    assert _sums(result, "total") == CONTANET_TOTALS[3]

    row = result[0]
    assert row.origen == "ERP"
    assert row.libro == "C"
    assert row.clave_cruce == "20515000001|01|F002|2001"  # serie mayúscula, numero sin ceros
    assert row.numero == "2001"
    assert row.fecha_emision is not None and row.fecha_emision.isoformat() == "2026-11-02"
    assert row.base_gravada == Decimal("3703")
    assert row.igv == Decimal("666.54")
    assert row.total == Decimal("4369.54")


def test_contanet_cabeceras_tolerante_mayusculas_y_espacios(tmp_path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(
        [
            " periodo ",
            " cuo ",
            "fecha_emision",
            "fecha_vcto",
            "tipo_cp",
            "serie",
            "numero",
            "tipo_doc_prov",
            " ruc prov ",
            "razon_social_prov",
            "base imponible",
            "igv",
            "inafecto_exonerado",
            "otros_tributos",
            "total",
            "moneda",
            "tipo_cambio",
            "estado",
        ]
    )
    sheet.append(["202611", "C1", "02/11/2026", "02/11/2026", "01", "f001", "0009", "6", "20515000001", "X", "100", "18", "0", "0", "118", "PEN", "1", "1"])
    path = tmp_path / "contanet_case.xlsx"
    workbook.save(path)
    workbook.close()

    with path.open("rb") as file:
        result = ContanetImporter().parse(file)

    assert result.errores == []
    assert len(result) == 1
    assert result[0].clave_cruce == "20515000001|01|F001|9"
    assert result[0].serie == "F001"


def test_linea_invalida_va_a_errores_sin_tumbar(tmp_path: Path) -> None:
    original = (FIXTURES / "compras_rce.txt").read_text(encoding="utf-8-sig")
    invalid = tmp_path / "rce_invalida.txt"
    invalid.write_text(original + "\nno-tiene-separadores|\n", encoding="utf-8")

    with invalid.open("rb") as file:
        result = SIRE_RCEImporter().parse(file)

    assert len(result) == 25
    assert len(result.errores) == 1
    error = result.errores[0]
    assert error.linea == 27
    assert error.motivo
    assert error.raw == "no-tiene-separadores|"
