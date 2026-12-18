"""Interfaz de almacenamiento de archivos privados y sus implementaciones.

La API solo conoce esta interfaz. La demo usa un Modal Volume; desarrollo usa
disco local y las pruebas usan memoria. Cambiar de backend no toca los endpoints.
"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Protocol

from app.core.config import settings

CHUNK = 64 * 1024


class AlmacenamientoArchivos(Protocol):
    async def guardar(self, clave: str, origen: BinaryIO | Path) -> None: ...

    def leer(self, clave: str) -> AsyncIterator[bytes]: ...

    async def copiar(self, origen: str, destino: str) -> None: ...

    async def borrar(self, clave: str) -> None: ...

    async def existe(self, clave: str) -> bool: ...


class AlmacenamientoLocal:
    def __init__(self, directorio: str | None = None) -> None:
        self.directorio = Path(directorio or settings.archivos_local_dir)
        self.directorio.mkdir(parents=True, exist_ok=True)

    def _ruta(self, clave: str) -> Path:
        destino = self.directorio / clave
        if destino.parent.resolve() != self.directorio.resolve():
            raise ValueError("Clave de almacenamiento no válida.")
        return destino

    async def guardar(self, clave: str, origen: BinaryIO | Path) -> None:
        destino = self._ruta(clave)

        def copiar() -> None:
            if isinstance(origen, Path):
                shutil.copyfile(origen, destino)
                return
            origen.seek(0)
            with destino.open("wb") as salida:
                while bloque := origen.read(CHUNK):
                    salida.write(bloque)

        await asyncio.to_thread(copiar)

    async def leer(self, clave: str) -> AsyncIterator[bytes]:
        with self._ruta(clave).open("rb") as archivo:
            while bloque := archivo.read(CHUNK):
                yield bloque

    async def copiar(self, origen: str, destino: str) -> None:
        await asyncio.to_thread(
            shutil.copyfile, self._ruta(origen), self._ruta(destino)
        )

    async def borrar(self, clave: str) -> None:
        await asyncio.to_thread(self._ruta(clave).unlink, missing_ok=True)

    async def existe(self, clave: str) -> bool:
        return self._ruta(clave).is_file()


class AlmacenamientoFalso:
    """Almacenamiento en memoria, usado por los tests."""

    def __init__(self) -> None:
        self.objetos: dict[str, bytes] = {}

    async def guardar(self, clave: str, origen: BinaryIO | Path) -> None:
        if isinstance(origen, Path):
            self.objetos[clave] = origen.read_bytes()
            return
        origen.seek(0)
        self.objetos[clave] = origen.read()

    async def leer(self, clave: str) -> AsyncIterator[bytes]:
        contenido = self.objetos.get(clave) or self.objetos.get(clave + ".txt") or self.objetos.get(clave + ".csv") or self.objetos.get(clave + ".pdf")
        if contenido is None:
            raise KeyError(clave)
        for inicio in range(0, len(contenido), CHUNK):
            yield contenido[inicio : inicio + CHUNK]

    async def copiar(self, origen: str, destino: str) -> None:
        self.objetos[destino] = self.objetos[origen]

    async def borrar(self, clave: str) -> None:
        self.objetos.pop(clave, None)

    async def existe(self, clave: str) -> bool:
        return clave in self.objetos

    def reiniciar(self) -> None:
        self.objetos.clear()


class AlmacenamientoModal:
    """Modal Volume creado con `create_if_missing` en `modal_app.py`.

    `batch_upload.put_file` acepta una ruta local: el multipart se escribió
    antes en un temporal, así que el archivo nunca pasa entero por memoria.
    """

    def __init__(self, nombre: str | None = None) -> None:
        import modal

        self._volumen = modal.Volume.from_name(
            nombre or settings.archivos_modal_volume, create_if_missing=True
        )

    async def guardar(self, clave: str, origen: BinaryIO | Path) -> None:
        def subir() -> None:
            with self._volumen.batch_upload() as lote:
                # put_file acepta ruta o objeto binario; el flujo del upload
                # ya está en disco (spooled), así que no se carga entero.
                lote.put_file(str(origen) if isinstance(origen, Path) else origen, clave)

        await asyncio.to_thread(subir)

    async def leer(self, clave: str) -> AsyncIterator[bytes]:
        async for bloque in self._volumen.read_file(clave):
            yield bloque

    async def copiar(self, origen: str, destino: str) -> None:
        temporal = Path(settings.archivos_local_dir) / f"copia-{destino}"
        temporal.parent.mkdir(parents=True, exist_ok=True)
        with temporal.open("wb") as archivo:
            async for bloque in self.leer(origen):
                archivo.write(bloque)
        try:
            await self.guardar(destino, temporal)
        finally:
            temporal.unlink(missing_ok=True)

    async def borrar(self, clave: str) -> None:
        await asyncio.to_thread(self._volumen.remove_file, clave)

    async def existe(self, clave: str) -> bool:
        try:
            async for _bloque in self.leer(clave):
                return True
            return True
        except Exception:
            return False


@lru_cache(maxsize=8)
def obtener_almacenamiento(backend: str | None = None) -> AlmacenamientoArchivos:
    nombre = backend or settings.archivos_storage_backend
    if nombre == "fake":
        return AlmacenamientoFalso()
    if nombre == "local":
        return AlmacenamientoLocal()
    if nombre == "modal_volume":
        return AlmacenamientoModal()
    raise ValueError(f"Backend de archivos desconocido: {nombre}")
