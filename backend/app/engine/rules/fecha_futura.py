"""Fecha de emisión posterior al último día del período."""

from __future__ import annotations

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.rules.common import (
    clave_comprobante,
    compras,
    fecha_de,
    ids_detalle,
    ultimo_dia_periodo,
)


class FechaFutura:
    codigo = "FECHA_FUTURA"
    version = 1
    descripcion = "Fecha de emisión posterior al último día del período; no alerta meses anteriores."
    severidad_default: Severidad = "ambar"
    nivel = "validacion"

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        limite = ultimo_dia_periodo(contexto.anio_mes)
        if limite is None:
            return []

        alertas: list[AlertaDraft] = []
        for comprobante in compras(contexto):
            fecha = fecha_de(comprobante.fecha_emision)
            if fecha is None or fecha <= limite:
                continue
            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=clave_comprobante(comprobante),
                    severidad=self.severidad_default,
                    detalle={
                        "clave_cruce": comprobante.clave_cruce,
                        "esperado": {"fecha_emision_maxima": limite.isoformat()},
                        "encontrado": {"fecha_emision": fecha.isoformat()},
                        **ids_detalle([comprobante]),
                    },
                )
            )
        return alertas


register(FechaFutura())
