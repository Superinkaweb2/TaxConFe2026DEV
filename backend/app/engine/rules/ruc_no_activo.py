"""RUC de contraparte que no figura ACTIVO en el padrón."""

from __future__ import annotations

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.ruc import ruc_valido
from app.engine.rules.common import comprobantes_por_ruc, detalle_padron, ids_detalle


class RUCNoActivo:
    codigo = "RUC_NO_ACTIVO"
    version = 1
    descripcion = "RUC de contraparte con estado distinto de ACTIVO en padron_sunat."
    severidad_default: Severidad = "ambar"
    nivel = "validacion"
    requiere_padron = True

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        alertas: list[AlertaDraft] = []
        for ruc, filas in comprobantes_por_ruc(contexto).items():
            if not ruc_valido(ruc):
                continue
            padron = contexto.padron.get(ruc)
            if padron is None:
                continue
            estado = (padron.estado or "").strip().upper()
            if not estado or estado == "ACTIVO":
                continue
            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=ruc,
                    severidad=self.severidad_default,
                    detalle={
                        "ruc": ruc,
                        "esperado": {"estado": "ACTIVO"},
                        "encontrado": {"estado": padron.estado, **detalle_padron(padron)},
                        **ids_detalle(filas),
                    },
                )
            )
        return alertas


register(RUCNoActivo())
