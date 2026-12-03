"""Registro de reglas puras por codigo/version."""

from __future__ import annotations

from app.engine.base import Regla

REGISTRY: dict[tuple[str, int], Regla] = {}


def register(regla: Regla) -> None:
    REGISTRY[(regla.codigo, regla.version)] = regla


def get(codigo: str, version: int) -> Regla:
    return REGISTRY[(codigo, version)]


def all_reglas() -> list[Regla]:
    return [REGISTRY[key] for key in sorted(REGISTRY)]
