"""IGV marcado como inconsistente por el parser de importación."""

from __future__ import annotations

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.rules.common import clave_comprobante, compras, ids_detalle, monto


class IGVInconsistente:
    codigo = "IGV_INCONSISTENTE"
    version = 1
    descripcion = "El importe de IGV no cumple el invariante anotado durante la importación."
    severidad_default: Severidad = "ambar"
    nivel = "validacion"

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        alertas: list[AlertaDraft] = []
        for comprobante in compras(contexto):
            fallidas = list((comprobante.extra or {}).get("invariantes_fallidas") or [])
            if "IGV_INCONSISTENTE" not in fallidas:
                continue
            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=clave_comprobante(comprobante),
                    severidad=self.severidad_default,
                    detalle={
                        "clave_cruce": comprobante.clave_cruce,
                        "esperado": {"invariantes_fallidas": [], "cumple": True},
                        "encontrado": {
                            "invariantes_fallidas": fallidas,
                            "cumple": False,
                            "base_gravada": monto(comprobante.base_gravada),
                            "igv": monto(comprobante.igv),
                            "total": monto(comprobante.total),
                        },
                        **ids_detalle([comprobante]),
                    },
                )
            )
        return alertas


register(IGVInconsistente())
