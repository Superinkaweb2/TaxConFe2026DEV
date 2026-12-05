"""Prompt en español y esquema JSON estricto para el asistente."""

import json

from app.rag.retrieve import Fragmento, NIVEL_ETIQUETAS

SISTEMA = """Eres el asistente consultor tributario de FF Asesoría Fiscal (Perú). Solo lees; no
presentas declaraciones, no ejecutas pagos ni envías nada al cliente.

REGLAS ABSOLUTAS:
1. Responde SOLO con la información de los FRAGMENTOS numerados. No uses conocimiento propio.
2. Cada afirmación normativa debe llevar su cita [F#]. Sin cita, no la escribas.
3. Jerarquía: 1 Norma vigente > 2 Informes/oficios SUNAT > 3 RTF de observancia obligatoria
   > 4 otras RTF y casaciones. Si hay conflicto, muestra AMBAS posturas con su nivel y NO concluyas.
4. Si los fragmentos no bastan, responde con sin_evidencia=true y explica qué falta.
5. Nunca inventes números de norma, artículos, fechas ni resoluciones.
6. Los hallazgos numéricos vienen de las alertas del motor; explícalos, no los recalcules.
7. Los documentos marcados es_prueba=true son ficticios: indica que son pruebas y nunca los
   presentes como normativa real.

FORMATO: devuelve únicamente JSON con respuesta, citas, conflicto y sin_evidencia.
Cada cita contiene fragmento_id y una cita_textual literal de al menos 20 caracteres.
"""

RESPUESTA_SCHEMA = {
    "type": "object",
    "properties": {
        "respuesta": {"type": "string"},
        "citas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "fragmento_id": {"type": "string"},
                    "cita_textual": {"type": "string"},
                },
                "required": ["fragmento_id", "cita_textual"],
                "additionalProperties": False,
            },
        },
        "conflicto": {"type": "boolean"},
        "sin_evidencia": {"type": "boolean"},
    },
    "required": ["respuesta", "citas", "conflicto", "sin_evidencia"],
    "additionalProperties": False,
}


def contexto_json(fragmentos: list[Fragmento]) -> str:
    contexto = []
    for fragmento in fragmentos:
        contexto.append(
            {
                "fragmento_id": fragmento.fragmento_id,
                "nivel": fragmento.nivel,
                "nivel_etiqueta": NIVEL_ETIQUETAS[fragmento.nivel],
                "titulo": fragmento.titulo,
                "numero": fragmento.numero,
                "referencia": fragmento.referencia,
                "tema": fragmento.tema,
                "postura": fragmento.postura,
                "es_prueba": fragmento.es_prueba,
                "texto": fragmento.texto,
            }
        )
    return json.dumps(contexto, ensure_ascii=False)


def construir_prompt(
    pregunta: str,
    fragmentos: list[Fragmento],
    conflicto: bool,
    motivo_error: str | None = None,
) -> tuple[str, str]:
    usuario = (
        f"PREGUNTA:\n{pregunta}\n\n"
        f"CONFLICTO_DETECTADO_POR_CODIGO: {str(conflicto).lower()}\n\n"
        f"FRAGMENTOS (JSON):\n{contexto_json(fragmentos)}"
    )
    if motivo_error:
        usuario += (
            "\n\nTu respuesta anterior fue RECHAZADA por el validador. "
            f"Corrige este motivo sin añadir información nueva: {motivo_error}"
        )
    return SISTEMA, usuario
