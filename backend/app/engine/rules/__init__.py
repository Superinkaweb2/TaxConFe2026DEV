"""Reglas del motor. Importar este paquete registra todas las reglas."""

from app.engine.rules import (  # noqa: F401
    comp_duplicado,
    cruce_erp_sin_sire,
    cruce_importe_diferente,
    cruce_sire_sin_erp,
    fecha_futura,
    igv_inconsistente,
    total_inconsistente,
)
