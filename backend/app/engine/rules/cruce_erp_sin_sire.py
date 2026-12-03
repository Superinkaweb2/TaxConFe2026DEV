"""Comprobante de compras en el ERP que no existe en SIRE."""

from __future__ import annotations

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.rules.common import compras_de, ids_detalle, primero_por_clave


class CruceERPSinSIRE:
    codigo = "CRUCE_ERP_SIN_SIRE"
    version = 1
    descripcion = "Comprobante de compras presente en el ERP y ausente en SIRE."
    severidad_default: Severidad = "ambar"
    nivel = "cruce"

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        sire = primero_por_clave(compras_de(contexto, "SIRE"))
        erp = primero_por_clave(compras_de(contexto, "ERP"))
        alertas: list[AlertaDraft] = []
        for clave, comprobante in erp.items():
            if clave in sire:
                continue
            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=clave,
                    severidad=self.severidad_default,
                    detalle={
                        "clave_cruce": clave,
                        "esperado": {"en_sire": True},
                        "encontrado": {"en_sire": False, "en_erp": True},
                        **ids_detalle([comprobante]),
                    },
                )
            )
        return alertas


register(CruceERPSinSIRE())
