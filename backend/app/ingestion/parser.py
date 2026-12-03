"""Parsers por layout declarativo YAML; no hay posiciones ni cabeceras fijas."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, BinaryIO

from openpyxl import load_workbook
from pydantic import ValidationError

from app.core.config import settings
from app.ingestion.importer import LineaInvalida, ParseResult
from app.ingestion.layout import Layout, load_layout
from app.ingestion.models import NormalizedComprobante

TOLERANCIA = Decimal("0.02")

COMPROBANTE_FIELDS = {
    "anio_mes",
    "origen",
    "libro",
    "tipo_cp",
    "serie",
    "numero",
    "fecha_emision",
    "ruc_contraparte",
    "moneda",
    "tipo_cambio",
    "base_gravada",
    "base_no_gravada",
    "igv",
    "isc",
    "total",
    "detraccion",
}


def _norm_header(value: Any) -> str:
    text = str(value).strip().casefold()
    return re.sub(r"\s+", "_", text)


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        number = value
    else:
        text = str(value).strip()
        if not text:
            return None
        number = Decimal(text)
    if not number.is_finite():
        raise ValueError(f"monto no parseable: {value!r}")
    return number


def _parse_date(value: Any, formato: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    return datetime.strptime(text, formato).date()


def _normalize_serie(value: Any) -> str:
    return (_clean_text(value) or "").upper()


def _normalize_numero(value: Any) -> str:
    text = _clean_text(value) or ""
    # número sin ceros a la izquierda; '00000000' -> '0'
    return text.lstrip("0") or "0"


def _clave_cruce(
    *, ruc_contraparte: str | None, tipo_cp: str, serie: str, numero: str
) -> str:
    return "|".join([ruc_contraparte or "", tipo_cp, serie, numero])


class LayoutImporter:
    """Implementacion generica basada en `app/ingestion/layouts/*.yaml`."""

    def __init__(self, layout_name: str) -> None:
        self.layout: Layout = load_layout(layout_name)

    def parse(self, file: BinaryIO) -> ParseResult:
        if self.layout.formato == "xlsx":
            return self._parse_xlsx(file)
        return self._parse_txt(file)

    def _parse_txt(self, file: BinaryIO) -> ParseResult:
        raw_data = file.read()
        text = raw_data.decode("utf-8-sig") if isinstance(raw_data, bytes) else raw_data
        lines = text.splitlines()
        separator = self.layout.separador or "|"

        result = ParseResult()
        start = self.layout.filas_cabecera
        for line_no, line in enumerate(lines, start=1):
            if line_no <= start:
                continue
            if not line.strip():
                continue

            parts = line.split(separator)
            mapping = {
                str(source_key): parts[int(source_key)]
                for source_key in self.layout.columnas
                if source_key.isdigit() and int(source_key) < len(parts)
            }
            self._add_row(result, mapping, line_no=line_no, raw=line)

        return result

    def _parse_xlsx(self, file: BinaryIO) -> ParseResult:
        workbook = load_workbook(file, read_only=True, data_only=True)
        worksheet = workbook.active

        result = ParseResult()
        rows = list(worksheet.iter_rows(values_only=True))
        workbook.close()

        header_index = self.layout.filas_cabecera
        header_row = rows[header_index - 1] if header_index >= 1 else rows[0]
        header_names = [_norm_header(cell) for cell in header_row]
        header_map = {name: index for index, name in enumerate(header_names) if name}

        data_start = header_index if header_index >= 1 else 0
        for line_no, row_values in enumerate(rows[data_start:], start=header_index + 1):
            if not any(cell is not None and str(cell).strip() for cell in row_values):
                continue

            mapping: dict[str, Any] = {}
            for source_key in self.layout.columnas:
                index = header_map.get(_norm_header(source_key))
                if index is not None and index < len(row_values):
                    mapping[source_key] = row_values[index]

            raw = "|".join("" if cell is None else str(cell) for cell in row_values)
            self._add_row(result, mapping, line_no=line_no, raw=raw)

        return result

    def _add_row(
        self, result: ParseResult, mapping: dict[str, Any], *, line_no: int, raw: str
    ) -> None:
        try:
            row, otros = self._normalize_row(mapping)
            row = self._validate(row, otros)
            result.append(row.model_copy(update={"linea_origen": line_no}))
        except (ValueError, InvalidOperation, ValidationError) as exc:
            result.errores.append(LineaInvalida(linea=line_no, motivo=str(exc), raw=raw))

    def _normalize_row(self, mapping: dict[str, Any]) -> tuple[NormalizedComprobante, Decimal]:
        values: dict[str, Any] = {
            "origen": self.layout.origen,
            "libro": self.layout.libro,
            "moneda": "PEN",
            "tipo_cp": "01",
            "numero": "",
            "serie": "",
            "ruc_contraparte": None,
            "clave_cruce": "",
        }
        extra: dict[str, Any] = {}
        otros = Decimal("0")

        normalized_sources = {_norm_header(key): value for key, value in mapping.items()}

        for source_key, field in self.layout.columnas.items():
            value = normalized_sources.get(_norm_header(source_key))
            if value is None or value == "":
                continue

            if field == "otros":
                otros += _to_decimal(value) or Decimal("0")
                extra["otros"] = str(otros)
                continue

            if field.startswith("extra_"):
                extra[field.removeprefix("extra_")] = (
                    value.isoformat() if isinstance(value, (date, datetime)) else str(value).strip()
                )
                continue

            if field not in COMPROBANTE_FIELDS:
                raise ValueError(f"campo normalizado desconocido en layout: {field}")

            if field == "fecha_emision":
                values[field] = _parse_date(value, self.layout.formato_fecha)
            elif field in {
                "tipo_cambio",
                "base_gravada",
                "base_no_gravada",
                "igv",
                "isc",
                "total",
                "detraccion",
            }:
                values[field] = _to_decimal(value)
            elif field == "anio_mes":
                values[field] = str(value).strip()
            elif field == "tipo_cp":
                values[field] = str(value).strip().zfill(2)
            elif field == "serie":
                values[field] = _normalize_serie(value)
            elif field == "numero":
                values[field] = _normalize_numero(value)
            elif field == "ruc_contraparte":
                values[field] = str(value).strip()
            elif field == "moneda":
                values[field] = str(value).strip().upper() or "PEN"
            else:
                values[field] = str(value).strip()

        serie = _normalize_serie(values.get("serie"))
        numero = _normalize_numero(values.get("numero"))
        values["serie"] = serie
        values["numero"] = numero
        values["clave_cruce"] = _clave_cruce(
            ruc_contraparte=values.get("ruc_contraparte"),
            tipo_cp=str(values.get("tipo_cp") or "01"),
            serie=serie,
            numero=numero,
        )

        if not values.get("ruc_contraparte"):
            raise ValueError("falta ruc_contraparte")
        if not values.get("numero"):
            raise ValueError("falta numero")
        if not values.get("anio_mes"):
            raise ValueError("falta anio_mes")

        if extra:
            values["extra"] = extra

        return NormalizedComprobante.model_validate(values), otros

    def _validate(self, row: NormalizedComprobante, otros: Decimal) -> NormalizedComprobante:
        base = row.base_gravada
        igv = row.igv if row.igv is not None else Decimal("0")
        igv_tasa = self.layout.igv_tasa if self.layout.igv_tasa is not None else settings.igv_rate
        invariantes_fallidas: list[str] = []

        if base is not None:
            if abs(base * igv_tasa - igv) > TOLERANCIA:
                invariantes_fallidas.append("IGV_INCONSISTENTE")

            if row.total is not None:
                others_total = (
                    (row.base_no_gravada or Decimal("0"))
                    + (row.isc or Decimal("0"))
                    + otros
                )
                if abs(base + igv + others_total - row.total) > TOLERANCIA:
                    invariantes_fallidas.append("TOTAL_INCONSISTENTE")

        if not invariantes_fallidas:
            return row

        extra = dict(row.extra or {})
        extra["invariantes_fallidas"] = invariantes_fallidas
        return row.model_copy(update={"extra": extra})
