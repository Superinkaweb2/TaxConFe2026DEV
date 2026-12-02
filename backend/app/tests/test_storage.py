"""Pruebas de almacenamiento local."""

from pathlib import Path

import pytest

from app.core.storage import LocalFileStorage


def test_guardar_leer_y_borrar(tmp_path: Path) -> None:
    storage = LocalFileStorage(tmp_path / "uploads")
    key = "empresa/anio/sha256"

    assert storage.save(key, b"contenido") == key
    assert storage.exists(key) is True
    with storage.open(key) as file:
        assert file.read() == b"contenido"

    storage.delete(key)
    assert storage.exists(key) is False
    storage.delete(key)  # idempotente si ya no existe


def test_key_no_puede_salir_del_root(tmp_path: Path) -> None:
    storage = LocalFileStorage(tmp_path)
    with pytest.raises(ValueError):
        storage.save("../fuera", b"x")
