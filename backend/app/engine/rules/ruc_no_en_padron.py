"""RUC válido de contraparte que no existe en el padrón."""

from __future__ import annotations

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.ruc import ruc_valido
from app.engine.rules.common import comprobantes_por_ruc, ids_detalle


class RUCNoEnPadron:
    codigo = "RUC_NO_EN_PADRON"
    version = 1
    descripcion = "RUC de contraparte válido que no se encuentra en padron_sunat."
    severidad_default: Severidad = "ambar"
    nivel = "validacion"
    requiere_padron = True

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        alertas: list[AlertaDraft] = []
        for ruc, filas in comprobantes_por_ruc(contexto).items():
            if not ruc_valido(ruc):
                continue
            if ruc in contexto.padron:
                continue
            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=ruc,
                    severidad=self.severidad_default,
                    detalle={
                        "ruc": ruc,
                        "esperado": {"en_padron": True},
                        "encontrado": {"en_padron": False},
                        **ids_detalle(filas),
                    },
                )
            )
        return alertas


register(RUCNoEnPadron())
