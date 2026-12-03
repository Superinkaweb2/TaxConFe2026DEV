"""T3.0: app role ARQ, invariantes no rechazan, tasa configurable y negativos."""

from __future__ import annotations

import inspect
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook

from app.core.config import settings
from app.ingestion.contanet import ContanetImporter
from app.workers import tasks
from app.workers.queue import enqueue_import_file

HEADERS = [
    "PERIODO", "CUO", "FECHA_EMISION", "FECHA_VCTO", "TIPO_CP", "SERIE", "NUMERO",
    "TIPO_DOC_PROV", "RUC_PROV", "RAZON_SOCIAL_PROV", "BASE_IMPONIBLE", "IGV",
    "INAFECTO_EXONERADO", "OTROS_TRIBUTOS", "TOTAL", "MONEDA", "TIPO_CAMBIO", "ESTADO",
]


def _xlsx(tmp_path: Path, name: str, row: list[object]) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(HEADERS)
    sheet.append(row)
    path = tmp_path / name
    workbook.save(path)
    workbook.close()
    return path


def test_arq_app_role_empresa_id_y_set_config_antes_de_lectura() -> None:
    assert list(inspect.signature(tasks.import_file).parameters) == ["ctx", "empresa_id", "carga_id"]
    assert list(inspect.signature(enqueue_import_file).parameters) == ["empresa_id", "carga_id"]
    assert tasks._app_dsn() == settings.database_url_app.replace("postgresql+asyncpg://", "postgresql://")
    assert settings.database_url_app.startswith("postgresql+asyncpg://chullpi_app:")
    assert not hasattr(tasks, "_owner_dsn")
    source = inspect.getsource(tasks.import_file)
    assert "_app_dsn" in source
    assert source.index("_set_local_empresa_ids") < source.index("conn.fetchrow")


def test_invariante_fallida_se_importa_y_anota_extra(tmp_path: Path) -> None:
    path = _xlsx(
        tmp_path,
        "invariante.xlsx",
        ["202611", "C1", "02/11/2026", "02/11/2026", "01", "F001", "1", "6", "20131312955", "X", "100", "17", "0", "0", "118", "PEN", "1", "1"],
    )
    with path.open("rb") as file:
        result = ContanetImporter().parse(file)

    assert len(result) == 1
    assert result.errores == []
    assert result[0].extra is not None
    assert result[0].extra["invariantes_fallidas"] == ["IGV_INCONSISTENTE", "TOTAL_INCONSISTENTE"]
    assert result[0].base_gravada == Decimal("100")


def test_solo_ilegibles_se_rechazan_no_invariantes(tmp_path: Path) -> None:
    # importe no parseable
    bad_amount = _xlsx(
        tmp_path, "monto.xlsx",
        ["202611", "C1", "02/11/2026", "02/11/2026", "01", "F001", "1", "6", "20131312955", "X", "abc", "18", "0", "0", "118", "PEN", "1", "1"],
    )
    with bad_amount.open("rb") as file:
        assert ContanetImporter().parse(file).errores

    # fecha no parseable
    bad_date = _xlsx(
        tmp_path, "fecha.xlsx",
        ["202611", "C1", "no-fecha", "02/11/2026", "01", "F001", "1", "6", "20131312955", "X", "100", "18", "0", "0", "118", "PEN", "1", "1"],
    )
    with bad_date.open("rb") as file:
        assert ContanetImporter().parse(file).errores

    # RUC no parseable / ausente
    bad_ruc = _xlsx(
        tmp_path, "ruc.xlsx",
        ["202611", "C1", "02/11/2026", "02/11/2026", "01", "F001", "1", "6", "", "X", "100", "18", "0", "0", "118", "PEN", "1", "1"],
    )
    with bad_ruc.open("rb") as file:
        assert ContanetImporter().parse(file).errores


def test_tasa_igv_configurable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "igv_rate", Decimal("0.10"))
    path = _xlsx(
        tmp_path, "tasa.xlsx",
        ["202611", "C1", "02/11/2026", "02/11/2026", "01", "F001", "1", "6", "20131312955", "X", "100", "10", "0", "0", "110", "PEN", "1", "1"],
    )
    with path.open("rb") as file:
        result = ContanetImporter().parse(file)
    assert result.errores == []
    assert not (result[0].extra or {}).get("invariantes_fallidas")


def test_montos_negativos_notas_credito(tmp_path: Path) -> None:
    path = _xlsx(
        tmp_path, "credito.xlsx",
        ["202611", "C1", "02/11/2026", "02/11/2026", "07", "FC01", "1", "6", "20131312955", "X", "-100", "-18", "0", "0", "-118", "PEN", "1", "1"],
    )
    with path.open("rb") as file:
        result = ContanetImporter().parse(file)
    assert result.errores == []
    assert not (result[0].extra or {}).get("invariantes_fallidas")
    assert result[0].base_gravada == Decimal("-100")
    assert result[0].igv == Decimal("-18")
    assert result[0].total == Decimal("-118")
