"""Parser del padrón de prueba (`padron_test_v0`), no formato oficial SUNAT."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from app.ingestion.layout import LAYOUT_DIR

_CAMPOS = {"ruc", "razon_social", "estado", "condicion", "no_habido", "ssco"}
_RUC_RE = re.compile(r"^\d{11}$")


class PadronLayout(BaseModel):
    """Posiciones o nombres de columna del archivo de padrón de prueba."""

    nombre: str
    formato: str = "txt"
    separador: str | None = "|"
    filas_cabecera: int = 0
    columnas: dict[str, str]


class PadronRowData(BaseModel):
    """Una fila válida del padrón; el RUC se conserva como texto."""

    ruc: str = Field(min_length=11, max_length=11)
    razon_social: str | None = None
    estado: str | None = None
    condicion: str | None = None
    no_habido: bool = False
    ssco: bool = False


class LineaPadronInvalida(BaseModel):
    linea: int
    motivo: str
    raw: str | None = None


class PadronParseResult(BaseModel):
    filas: list[PadronRowData] = Field(default_factory=list)
    errores: list[LineaPadronInvalida] = Field(default_factory=list)


def load_padron_layout(name: str = "padron_test_v0") -> PadronLayout:
    path = LAYOUT_DIR / f"{name}.yaml"
    with path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)
    layout = PadronLayout.model_validate(data)
    desconocidos = set(layout.columnas.values()) - _CAMPOS
    if desconocidos:
        raise ValueError(f"campos desconocidos en layout de padrón: {sorted(desconocidos)}")
    return layout


def _texto(value: Any) -> str | None:
    if value is None:
        return None
    texto = str(value).strip()
    return texto or None


def _booleano(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    texto = str(value or "").strip().casefold()
    return texto in {"1", "true", "si", "sí", "s", "yes", "x"}


def parse_padron_text(texto: str, layout: PadronLayout | None = None) -> PadronParseResult:
    layout = layout or load_padron_layout()
    separador = layout.separador or "|"
    resultado = PadronParseResult()

    for numero_linea, linea in enumerate(texto.splitlines(), start=1):
        if numero_linea <= layout.filas_cabecera:
            continue
        if not linea.strip():
            continue

        partes = linea.split(separador)
        mapping = {
            clave: partes[int(clave)]
            for clave in layout.columnas
            if clave.isdigit() and int(clave) < len(partes)
        }
        try:
            values: dict[str, Any] = {}
            for origen, campo in layout.columnas.items():
                valor = mapping.get(origen)
                if campo == "ruc":
                    ruc = _texto(valor)
                    if ruc is None or not _RUC_RE.match(ruc):
                        raise ValueError("RUC debe tener 11 dígitos")
                    values["ruc"] = ruc
                elif campo in {"no_habido", "ssco"}:
                    values[campo] = _booleano(valor)
                else:
                    values[campo] = _texto(valor)
            resultado.filas.append(PadronRowData.model_validate(values))
        except (ValueError, ValidationError) as exc:
            resultado.errores.append(
                LineaPadronInvalida(linea=numero_linea, motivo=str(exc), raw=linea)
            )

    return resultado


def parse_padron_file(
    path: str | Path, layout: PadronLayout | None = None
) -> PadronParseResult:
    return parse_padron_text(
        Path(path).read_text(encoding="utf-8-sig"),
        layout=layout or load_padron_layout(),
    )
