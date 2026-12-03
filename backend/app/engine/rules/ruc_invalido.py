"""RUC de contraparte con longitud o dígito verificador inválido."""

from __future__ import annotations

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.ruc import digito_verificador_ruc, ruc_valido
from app.engine.rules.common import comprobantes_por_ruc, ids_detalle


class RUCInvalido:
    codigo = "RUC_INVALIDO"
    version = 1
    descripcion = "RUC de contraparte con longitud distinta de 11 o dígito verificador inválido."
    severidad_default: Severidad = "roja"
    nivel = "validacion"
    requiere_padron = False

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        alertas: list[AlertaDraft] = []
        for ruc, filas in comprobantes_por_ruc(contexto).items():
            if ruc_valido(ruc):
                continue

            esperado_dv = None
            if len(ruc) == 11 and ruc.isdigit():
                esperado_dv = digito_verificador_ruc(ruc[:10])
            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=ruc,
                    severidad=self.severidad_default,
                    detalle={
                        "ruc": ruc,
                        "esperado": {
                            "longitud": 11,
                            "digito_verificador": esperado_dv,
                            "ruc_valido": True,
                        },
                        "encontrado": {
                            "longitud": len(ruc),
                            "digito_verificador": ruc[10] if len(ruc) == 11 and ruc.isdigit() else None,
                            "ruc_valido": False,
                        },
                        **ids_detalle(filas),
                    },
                )
            )
        return alertas


register(RUCInvalido())
