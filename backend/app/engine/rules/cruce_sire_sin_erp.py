"""Comprobante de compras en SIRE que no existe en el ERP."""

from __future__ import annotations

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.rules.common import compras_de, ids_detalle, primero_por_clave


class CruceSIREsinERP:
    codigo = "CRUCE_SIRE_SIN_ERP"
    version = 1
    descripcion = "Comprobante de compras presente en SIRE y ausente en el ERP."
    severidad_default: Severidad = "ambar"
    nivel = "cruce"

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        sire = primero_por_clave(compras_de(contexto, "SIRE"))
        erp = primero_por_clave(compras_de(contexto, "ERP"))
        alertas: list[AlertaDraft] = []
        for clave, comprobante in sire.items():
            if clave in erp:
                continue
            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=clave,
                    severidad=self.severidad_default,
                    detalle={
                        "clave_cruce": clave,
                        "esperado": {"en_erp": True},
                        "encontrado": {"en_erp": False, "en_sire": True},
                        **ids_detalle([comprobante]),
                    },
                )
            )
        return alertas


register(CruceSIREsinERP())
