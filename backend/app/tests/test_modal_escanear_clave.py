"""Validación local de claves de archivo usadas por `escanear_archivo` en Modal."""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from modal_app import clave_archivo_valida  # noqa: E402


@pytest.mark.parametrize("extension", ["pdf", "docx", "xlsx", "txt", "csv"])
def test_acepta_claves_validas_con_formato_real(extension: str) -> None:
    assert clave_archivo_valida(f"{uuid4()}.{extension}")


def test_acepta_uuid_fijo_en_minusculas() -> None:
    assert clave_archivo_valida(
        "0a64b0d8-560d-4894-8bf3-ff1d24b9c57c.pdf"
    )


@pytest.mark.parametrize(
    "clave",
    [
        "",
        "   ",
        "..",
        "../",
        "../archivo.txt",
        "sub/archivo.txt",
        "sub\\archivo.txt",
        f"{uuid4()}.txt/..",
        f"{uuid4()}/archivo.txt",
        f"{uuid4()}.txt/archivo.txt",
        f"{uuid4()}..txt",
        f"../{uuid4()}.txt",
        f"{uuid4()}.exe",
        f"{uuid4()}.TXT",
        ".txt",
        f"{uuid4()}.",
    ],
)
def test_rechaza_claves_vacias_con_separadores_o_puntos_puntos(clave: str) -> None:
    assert not clave_archivo_valida(clave)


def test_rechaza_valores_que_no_son_texto() -> None:
    assert not clave_archivo_valida(None)  # type: ignore[arg-type]
