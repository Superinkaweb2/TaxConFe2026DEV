"""Almacenamiento de archivos originales, separado de la base de datos."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Protocol

from app.core.config import settings


class FileStorage(Protocol):
    """Contrato minimo para guardar archivos; S3 puede implementarlo despues."""

    def save(self, key: str, data: bytes) -> str:
        """Guarda `data` bajo `key` y devuelve la key usada."""
        ...

    def open(self, key: str) -> BinaryIO:
        """Abre el archivo en modo binario de lectura."""
        ...

    def exists(self, key: str) -> bool:
        """Indica si `key` existe."""
        ...

    def delete(self, key: str) -> None:
        """Borra `key`; no falla si no existe."""
        ...


class LocalFileStorage:
    """Implementacion local: `root/key`; `key` no puede escapar de `root`."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root if root is not None else settings.storage_local_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        if key.startswith("/") or key.startswith("\\"):
            raise ValueError("La key no puede ser absoluta")
        root = self.root.resolve()
        path = (root / key).resolve()
        if path != root and root not in path.parents:
            raise ValueError("La key no puede salir del directorio de storage")
        return path

    def save(self, key: str, data: bytes) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def open(self, key: str) -> BinaryIO:
        return self._path(key).open("rb")

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


@lru_cache
def get_storage() -> FileStorage:
    """Elige backend por `.env` (`STORAGE_BACKEND=local`); no acopla el resto."""
    backend = settings.storage_backend.lower()
    if backend == "local":
        return LocalFileStorage(settings.storage_local_dir)
    raise ValueError(f"Storage backend no soportado: {settings.storage_backend}")
