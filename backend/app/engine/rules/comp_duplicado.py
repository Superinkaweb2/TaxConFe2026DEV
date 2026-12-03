"""Misma clave_cruce repetida dentro de un mismo origen."""

from __future__ import annotations

from app.engine.base import AlertaDraft, Contexto, Severidad
from app.engine.registry import register
from app.engine.rules.common import compras, ids_detalle, origen_normalizado


class CompDuplicado:
    codigo = "COMP_DUPLICADO"
    version = 1
    descripcion = "Comprobante repetido con la misma clave_cruce dentro de un mismo origen."
    severidad_default: Severidad = "roja"
    nivel = "cruce"

    def evaluar(self, contexto: Contexto) -> list[AlertaDraft]:
        por_origen: dict[tuple[str, str], list] = {}
        for comprobante in compras(contexto):
            clave_cruce = (comprobante.clave_cruce or "").strip()
            if not clave_cruce:
                continue
            por_origen.setdefault((origen_normalizado(comprobante), clave_cruce), []).append(comprobante)

        alertas: list[AlertaDraft] = []
        for (origen, clave_cruce), filas in por_origen.items():
            if len(filas) < 2:
                continue
            alertas.append(
                AlertaDraft(
                    regla_codigo=self.codigo,
                    regla_version=self.version,
                    clave=f"{origen}|{clave_cruce}",
                    severidad=self.severidad_default,
                    detalle={
                        "clave_cruce": clave_cruce,
                        "origen": origen,
                        "esperado": {"repeticiones": 1},
                        "encontrado": {
                            "repeticiones": len(filas),
                            "lineas_origen": [
                                fila.linea_origen for fila in filas if fila.linea_origen is not None
                            ],
                        },
                        **ids_detalle(filas),
                    },
                )
            )
        return alertas


register(CompDuplicado())
