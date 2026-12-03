"""Diferencias de base, IGV o total en una misma clave SIRE/ERP."""

from __future__ import annotations

from decimal import Decimal

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.rules.common import (
    compras_de,
    decimal_o_cero,
    ids_detalle,
    monto,
    primero_por_clave,
)


class CruceImporteDiferente:
    codigo = "CRUCE_IMPORTE_DIFERENTE"
    version = 1
    descripcion = "Base gravada, IGV o total difieren entre SIRE y ERP para la misma clave."
    severidad_default: Severidad = "roja"
    nivel = "cruce"

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        sire = primero_por_clave(compras_de(contexto, "SIRE"))
        erp = primero_por_clave(compras_de(contexto, "ERP"))
        tolerancia = decimal_o_cero(contexto.tolerancia) or Decimal("0.01")

        alertas: list[AlertaDraft] = []
        for clave in sire.keys() & erp.keys():
            comprobante_sire = sire[clave]
            comprobante_erp = erp[clave]
            campos = ("base_gravada", "igv", "total")
            diferencias = [
                campo
                for campo in campos
                if abs(
                    decimal_o_cero(getattr(comprobante_sire, campo))
                    - decimal_o_cero(getattr(comprobante_erp, campo))
                )
                > tolerancia
            ]
            if not diferencias:
                continue

            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=clave,
                    severidad=self.severidad_default,
                    detalle={
                        "clave_cruce": clave,
                        "esperado": {
                            "origen": "SIRE",
                            "base_gravada": monto(comprobante_sire.base_gravada),
                            "igv": monto(comprobante_sire.igv),
                            "total": monto(comprobante_sire.total),
                        },
                        "encontrado": {
                            "origen": "ERP",
                            "base_gravada": monto(comprobante_erp.base_gravada),
                            "igv": monto(comprobante_erp.igv),
                            "total": monto(comprobante_erp.total),
                        },
                        "campos_diferentes": diferencias,
                        "tolerancia": str(tolerancia),
                        **ids_detalle([comprobante_sire, comprobante_erp]),
                    },
                )
            )
        return alertas


register(CruceImporteDiferente())
