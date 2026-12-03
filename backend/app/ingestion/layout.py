"""Formato declarativo de una importacion."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel

LAYOUT_DIR = Path(__file__).resolve().parent / "layouts"


class Layout(BaseModel):
    """Cada `columna` es clave de origen (posicion o encabezado) -> campo normalizado."""

    nombre: str
    tipo: str
    libro: str
    origen: str
    separador: str | None = "|"
    formato_fecha: str = "%d/%m/%Y"
    filas_cabecera: int = 0
    formato: str = "txt"
    columnas: dict[str, str]


def load_layout(name: str) -> Layout:
    path = LAYOUT_DIR / f"{name}.yaml"
    with path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)
    return Layout.model_validate(data)
