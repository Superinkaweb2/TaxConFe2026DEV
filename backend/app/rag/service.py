"""Servicio RAG: recupera, genera, valida, reintenta una vez o se abstiene."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import settings
from app.rag.prompts import RESPUESTA_SCHEMA, construir_prompt
from app.rag.providers import crear_embedding_provider, crear_llm_provider
from app.rag.providers.base import (
    EmbeddingProvider,
    LLMProvider,
    ProveedorNoDisponibleError,
)
from app.rag.retrieve import Fragmento, NIVEL_ETIQUETAS, recuperar
from app.rag.validate import validar_respuesta


@dataclass(frozen=True)
class ProveedoresRAG:
    llm: LLMProvider
    embeddings: EmbeddingProvider


def _abstencion(motivo: str) -> dict:
    mensajes = {
        "SIN_FRAGMENTOS": "No hay fragmentos vigentes y citables para responder.",
        "EVIDENCIA_BAJA": "La evidencia recuperada no alcanza el umbral mínimo.",
        "VALIDACION_FALLIDA": "No se pudo validar la respuesta y sus citas; se omite por seguridad.",
        "MODELO_NO_DISPONIBLE": "El asistente no está disponible en este momento",
    }
    return {
        "respuesta": mensajes[motivo],
        "citas": [],
        "conflicto": False,
        "abstencion": True,
        "motivo_abstencion": motivo,
        "fragmentos_usados": [],
    }


def _fragmento_resumen(fragmento: Fragmento) -> dict:
    return {
        "fragmento_id": fragmento.fragmento_id,
        "chunk_id": fragmento.id,
        "fuente_id": str(fragmento.fuente_id),
        "nivel": fragmento.nivel,
        "nivel_etiqueta": NIVEL_ETIQUETAS[fragmento.nivel],
        "numero": fragmento.numero,
        "referencia": fragmento.referencia,
        "score": fragmento.score,
    }


def _citas_desde_bd(salida: dict, fragmentos: list[Fragmento]) -> list[dict]:
    por_id = {fragmento.fragmento_id: fragmento for fragmento in fragmentos}
    citas = []
    for cita in salida["citas"]:
        fragmento = por_id[cita["fragmento_id"]]
        citas.append(
            {
                "fragmento_id": fragmento.fragmento_id,
                "chunk_id": fragmento.id,
                "fuente_id": str(fragmento.fuente_id),
                "titulo": fragmento.titulo,
                "numero": fragmento.numero,
                "nivel": fragmento.nivel,
                "nivel_etiqueta": NIVEL_ETIQUETAS[fragmento.nivel],
                "referencia": fragmento.referencia,
                "url_oficial": fragmento.url_oficial,
                "es_prueba": fragmento.es_prueba,
                "cita_textual": cita["cita_textual"],
            }
        )
    return citas


async def responder(
    pregunta: str,
    fecha_referencia: date | None = None,
    proveedores: ProveedoresRAG | None = None,
    engine: AsyncEngine | None = None,
    min_similarity: float | None = None,
) -> dict:
    """Responde con citas de la BD o se abstiene con un motivo controlado."""
    fecha = fecha_referencia or date.today()
    proveedores = proveedores or ProveedoresRAG(
        crear_llm_provider(), crear_embedding_provider()
    )
    motor_propio = engine is None
    engine = engine or create_async_engine(settings.database_url_rag)
    try:
        recuperacion = await recuperar(
            engine,
            pregunta,
            fecha,
            proveedores.embeddings,
            min_similarity,
        )
    finally:
        if motor_propio:
            await engine.dispose()
    if recuperacion.motivo_abstencion:
        return _abstencion(recuperacion.motivo_abstencion)

    fragmentos = recuperacion.fragmentos
    motivo_error = None
    for _intento in range(2):
        system, user = construir_prompt(
            pregunta, fragmentos, recuperacion.conflicto, motivo_error
        )
        try:
            salida = await proveedores.llm.generate(system, user, RESPUESTA_SCHEMA)
        except ProveedorNoDisponibleError:
            return _abstencion("MODELO_NO_DISPONIBLE")
        errores = validar_respuesta(salida, fragmentos, recuperacion.conflicto)
        if errores:
            motivo_error = " ".join(errores)
            continue

        conflicto = recuperacion.conflicto or salida["conflicto"]
        if salida["sin_evidencia"]:
            abstencion = _abstencion("EVIDENCIA_BAJA")
            abstencion["respuesta"] = salida["respuesta"]
            abstencion["conflicto"] = conflicto
            abstencion["fragmentos_usados"] = [
                _fragmento_resumen(fragmento) for fragmento in fragmentos
            ]
            return abstencion
        return {
            "respuesta": salida["respuesta"],
            "citas": _citas_desde_bd(salida, fragmentos),
            "conflicto": conflicto,
            "abstencion": False,
            "motivo_abstencion": None,
            "fragmentos_usados": [
                _fragmento_resumen(fragmento) for fragmento in fragmentos
            ],
        }

    # Nunca se devuelve el último texto inválido ni sus supuestas citas.
    return _abstencion("VALIDACION_FALLIDA")
