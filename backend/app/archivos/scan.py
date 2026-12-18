"""Escaneo antivirus detrás de una interfaz (Modal con spawn, o falso)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from app.archivos.almacenamiento import obtener_almacenamiento
from app.core.config import settings


@dataclass(frozen=True)
class ResultadoEscaneo:
    resultado: str  # limpio | infectado | error
    firmas: str
    detalle: str | None = None  # código corto; nunca contenido del archivo


class ProveedorEscaneo(Protocol):
    async def escanear(self, clave: str) -> ResultadoEscaneo: ...


class EscaneoFalso:
    """Detecta la cadena EICAR; cualquier otro archivo se considera limpio."""

    def __init__(self, almacen=None) -> None:
        self.almacen = almacen or obtener_almacenamiento()

    async def escanear(self, clave: str) -> ResultadoEscaneo:
        contenido = bytearray()
        async for bloque in self.almacen.leer(clave):
            contenido.extend(bloque)
            if normalizar_eicar(contenido):
                return ResultadoEscaneo("infectado", "fake-eicar-1", "eicar")
        return ResultadoEscaneo("limpio", "fake-eicar-1")


def normalizar_eicar(contenido: bytearray) -> bool:
    from app.archivos.seguridad import EICAR

    return EICAR.lower().encode("ascii") in bytes(contenido).lower()


class EscaneoModal:
    """Lanza `escanear_archivo` con `.spawn()` en Modal y espera su resultado.

    El trabajo pesado ocurre en otro contenedor (4 GiB, ClamAV en la imagen),
    nunca dentro del request de la API.
    """

    def __init__(
        self, app_name: str | None = None, function_name: str | None = None
    ) -> None:
        self.app_name = app_name or settings.modal_app_name
        self.function_name = function_name or settings.archivos_scan_function

    async def escanear(self, clave: str) -> ResultadoEscaneo:
        import modal

        funcion = modal.Function.from_name(self.app_name, self.function_name)
        llamada = funcion.spawn(clave)
        datos = await asyncio.to_thread(llamada.get)
        if not isinstance(datos, dict):
            return ResultadoEscaneo("error", "desconocido", "respuesta_invalida")
        return ResultadoEscaneo(
            str(datos.get("resultado", "error")),
            str(datos.get("firmas", "desconocido")),
            None if datos.get("detalle") is None else str(datos["detalle"]),
        )


@lru_cache(maxsize=8)
def obtener_escaneador(backend: str | None = None) -> ProveedorEscaneo:
    nombre = backend or settings.archivos_scan_backend
    if nombre == "fake":
        return EscaneoFalso(obtener_almacenamiento())
    if nombre == "modal":
        return EscaneoModal()
    raise ValueError(f"Backend de escaneo desconocido: {nombre}")
