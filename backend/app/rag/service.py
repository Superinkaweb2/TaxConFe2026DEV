"""Servicio RAG: recupera corpus y web, genera, valida o responde extractivo."""

import asyncio
import json
import logging
import math
import re
from dataclasses import dataclass, replace
from datetime import date
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import settings
from app.rag.limpieza import empieza_con_boilerplate, limpiar_fragmento_web
from app.rag.prompts import RESPUESTA_SCHEMA, construir_prompt
from app.rag.providers import crear_embedding_provider, crear_llm_provider
from app.rag.providers.base import (
    EmbeddingProvider,
    LLMProvider,
    ProveedorContextoExcedidoError,
    ProveedorNoDisponibleError,
    ProveedorRespuestaInvalidaError,
    ProveedorTimeoutError,
)
from app.archivos import tablas
from app.rag.normalizador import Normalizacion, normalizar_consulta
from app.rag.privado import ArchivosContexto, recuperar_privado
from app.rag.retrieve import (
    Fragmento,
    NIVEL_ETIQUETAS,
    Recuperacion,
    _hay_conflicto,
    recuperar,
)
from app.rag.validate import normalizar, validar_respuesta
from app.rag.web import (
    es_pregunta_temporal,
    recuperar_web,
    resolver_directo_web,
)

logger = logging.getLogger(__name__)

TEXTO_EXTRACTIVO = (
    "No pude redactar una respuesta verificada; estos son los fragmentos más "
    "relevantes encontrados."
)
MAX_CITAS_EXTRACTIVAS = 3
MAX_CARACTERES_CITA_EXTRACTIVA = 600
TIEMPO_MAXIMO_WEB_SEGUNDOS = 25.0
# Incluye reintentos de generación/validación. Junto con los 25 s de web en
# paralelo, el peor camino controlado queda en 115 s, por debajo de 150 s.
TIEMPO_MAXIMO_GENERACION_SEGUNDOS = 90.0
CARACTERES_POR_TOKEN = 3.5
FRACCION_MAXIMA_CONTEXTO = 0.75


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
        "MODELO_TIMEOUT": "El asistente agotó el tiempo de respuesta.",
        "ENLACE_NO_ENCONTRADO": (
            "No se encontró un enlace oficial para esa sección; no se inventó "
            "ninguna URL."
        ),
        "CRONOGRAMA_NO_DISPONIBLE": (
            "No se pudo obtener el cronograma oficial vigente; no se inventaron fechas."
        ),
        "PERIODO_NO_COINCIDE": (
            "La fuente oficial muestra otro período; no se usaron esas fechas."
        ),
        "CONFIRMACION_REQUERIDA": (
            "La consulta necesita confirmación antes de aplicar una corrección."
        ),
        "CONSULTA_NO_ENTENDIDA": (
            "No se reconoció la consulta; no se inventó ninguna equivalencia."
        ),
    }
    return {
        "respuesta": mensajes.get(motivo, "No se pudo responder la consulta."),
        "citas": [],
        "conflicto": False,
        "abstencion": True,
        "motivo_abstencion": motivo,
        "modo": "abstencion",
        "motivo_modo": motivo,
        "fragmentos_usados": [],
    }


def _etiqueta_fuente(fragmento: Fragmento) -> str | None:
    if fragmento.origen == "web":
        return "Fuente web · no verificada"
    if fragmento.origen == "archivo":
        return "Documento propio · no oficial"
    return None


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
        "origen": fragmento.origen,
        "url_oficial": fragmento.url_oficial,
        "etiqueta_fuente": _etiqueta_fuente(fragmento),
    }


def _cita_desde_bd(fragmento: Fragmento, texto: str) -> dict:
    return {
        "fragmento_id": fragmento.fragmento_id,
        "chunk_id": fragmento.id,
        "fuente_id": str(fragmento.fuente_id),
        "titulo": fragmento.titulo,
        "numero": fragmento.numero,
        "nivel": fragmento.nivel,
        "nivel_etiqueta": NIVEL_ETIQUETAS[fragmento.nivel],
        "referencia": fragmento.referencia,
        "tema": fragmento.tema,
        "postura": fragmento.postura,
        "url_oficial": fragmento.url_oficial,
        "es_prueba": fragmento.es_prueba,
        "cita_textual": texto,
        "origen": fragmento.origen,
        "etiqueta_fuente": _etiqueta_fuente(fragmento),
    }


def _citas_desde_bd(salida: dict, fragmentos: list[Fragmento]) -> list[dict]:
    por_id = {fragmento.fragmento_id: fragmento for fragmento in fragmentos}
    return [
        _cita_desde_bd(por_id[cita["fragmento_id"]], cita["cita_textual"])
        for cita in salida["citas"]
    ]


def _extractivo(
    fragmentos: list[Fragmento], motivo: str, conflicto: bool
) -> dict:
    """Arma la respuesta con texto literal de las fuentes, no del modelo."""
    mejores = sorted(fragmentos, key=lambda item: (-item.score, item.id))[
        :MAX_CITAS_EXTRACTIVAS
    ]
    citas = [
        _cita_desde_bd(fragmento, fragmento.texto[:MAX_CARACTERES_CITA_EXTRACTIVA])
        for fragmento in mejores
    ]
    return {
        "respuesta": TEXTO_EXTRACTIVO,
        "citas": citas,
        "conflicto": conflicto,
        "abstencion": False,
        "motivo_abstencion": None,
        "modo": "extractivo",
        "motivo_modo": motivo,
        "fragmentos_usados": [
            _fragmento_resumen(fragmento) for fragmento in fragmentos
        ],
    }


def _respuesta_directa_web(directa: dict) -> dict:
    """Arma la respuesta determinista de enlace o cronograma sin llamar al LLM."""
    modo = str(directa.get("modo") or "enlace")
    abstencion = bool(directa.get("abstencion"))
    motivo = directa.get("motivo_abstencion") if abstencion else None
    url = directa.get("url")
    titulo = str(directa.get("titulo") or "")
    citas: list[dict] = []
    if url:
        citas.append(
            {
                "fragmento_id": "F1",
                "chunk_id": 0,
                "fuente_id": str(uuid5(NAMESPACE_URL, str(url))),
                "titulo": titulo or str(url),
                "numero": None,
                "nivel": 2,
                "nivel_etiqueta": "Fuente web",
                "referencia": None,
                "tema": None,
                "postura": None,
                "url_oficial": str(url),
                "es_prueba": False,
                "cita_textual": str(directa.get("cita_textual") or titulo or url),
                "origen": "web",
                "etiqueta_fuente": "Fuente web · no verificada",
            }
        )
    return {
        "respuesta": str(directa.get("respuesta") or ""),
        "citas": citas,
        # No hay chunk del corpus detrás de una respuesta directa; se evita
        # inventar un chunk_id en fragmentos_usados (la auditoría guarda []).
        "fragmentos_usados": [],
        "conflicto": False,
        "abstencion": abstencion,
        "motivo_abstencion": motivo,
        "modo": modo,
        "motivo_modo": None,
    }


def _respuesta_con_fuentes_oficiales(fragmentos: list[Fragmento]) -> dict | None:
    """Respuesta parcial con lo que sí dicen las fuentes oficiales consultadas.

    Se usa cuando el modelo declara que no hay evidencia suficiente: en vez de
    un «no encontré» seco, entrega el literal de las páginas oficiales
    recuperadas con su enlace y la etiqueta «Fuente web · no verificada». No
    afirma nada que no esté en esas páginas.
    """
    web = [fragmento for fragmento in fragmentos if fragmento.origen == "web"]
    if not web:
        return None
    mejores = sorted(web, key=lambda item: (-item.score, item.id))[
        :MAX_CITAS_EXTRACTIVAS
    ]
    citas = [
        _cita_desde_bd(fragmento, fragmento.texto[:MAX_CARACTERES_CITA_EXTRACTIVA])
        for fragmento in mejores
    ]
    partes = [
        "No logré una respuesta directa con la evidencia recuperada, pero esto "
        "es lo que dicen las fuentes oficiales consultadas:"
    ]
    for fragmento in mejores:
        enlace = fragmento.url_oficial or fragmento.titulo
        partes.append(f"«{fragmento.titulo}» ({enlace})")
        partes.append(fragmento.texto[:MAX_CARACTERES_CITA_EXTRACTIVA].strip())
    partes.append(
        "Fuente web · no verificada: revisa el documento original antes de "
        "usarlo; no se completaron datos que la fuente no contiene."
    )
    return {
        "respuesta": "\n".join(partes),
        "citas": citas,
        "conflicto": False,
        "abstencion": False,
        "motivo_abstencion": None,
        "modo": "extractivo",
        "motivo_modo": "RESPUESTA_PARCIAL",
        "fragmentos_usados": [
            _fragmento_resumen(fragmento) for fragmento in mejores
        ],
    }


async def _generar_con_reintento_timeout(
    llm: LLMProvider, system: str, user: str
) -> dict:
    """Un reintento exclusivo para tiempo agotado; otros errores suben de inmediato."""
    for intento in range(2):
        try:
            return await llm.generate(system, user, RESPUESTA_SCHEMA)
        except ProveedorTimeoutError:
            if intento == 1:
                raise
    raise AssertionError("El bucle de reintento de timeout no devolvió ni lanzó.")


async def _resolver_directo_si_habilitado(
    pregunta: str, fecha: date
) -> Recuperacion | None:
    """Intenta enlace/cronograma antes de crear proveedores o embeddings."""
    if not settings.web_retrieval_enabled:
        return None
    try:
        return await asyncio.wait_for(
            resolver_directo_web(pregunta, fecha),
            timeout=TIEMPO_MAXIMO_WEB_SEGUNDOS,
        )
    except Exception:
        return None


async def _recuperar_web_si_habilitada(
    pregunta: str,
    fecha: date,
    permitir_respuesta_directa: bool = True,
) -> Recuperacion | None:
    """Limita toda la vía web a 25 s y degrada al corpus sin propagar errores."""
    if not settings.web_retrieval_enabled:
        return None
    try:
        return await asyncio.wait_for(
            recuperar_web(
                pregunta,
                fecha,
                maximo_paginas=settings.web_max_pages,
                permitir_respuesta_directa=permitir_respuesta_directa,
            ),
            timeout=TIEMPO_MAXIMO_WEB_SEGUNDOS,
        )
    except Exception:
        return None


def _contiene_tabla_de_anios_anteriores(
    fragmento: Fragmento, fecha: date
) -> bool:
    """Detecta cronogramas/tablas de vencimiento ya superados en el corpus."""
    if fragmento.origen == "web":
        return False
    texto = normalizar(
        " ".join(
            parte or ""
            for parte in (fragmento.titulo, fragmento.referencia, fragmento.texto)
        )
    )
    anios = [int(valor) for valor in re.findall(r"\b20\d{2}\b", texto)]
    if not anios:
        return False

    renta_anual = re.search(r"cronograma(?:\s+de)?\s+renta\s+anual\s+(20\d{2})", texto)
    if renta_anual and int(renta_anual.group(1)) < fecha.year:
        return True

    es_tabla_fechas = any(
        marcador in texto
        for marcador in (
            "cronograma",
            "calendario de vencimiento",
            "fecha de vencimiento",
            "fechas de vencimiento",
        )
    )
    return es_tabla_fechas and max(anios) < fecha.year


def _limpiar_corpus_para_contexto(
    fragmentos: list[Fragmento],
) -> list[Fragmento]:
    """Limpia solo en memoria los fragmentos antiguos con navegación inicial."""
    limpios: list[Fragmento] = []
    for fragmento in fragmentos:
        if fragmento.origen == "web" or not empieza_con_boilerplate(fragmento.texto):
            limpios.append(fragmento)
            continue
        texto = limpiar_fragmento_web(fragmento.texto)
        if texto:
            limpios.append(replace(fragmento, texto=texto))
    return limpios


def _es_consulta_corpus_primero(pregunta: str) -> bool:
    """Normas y conceptos se apoyan primero en el corpus verificado."""
    texto = normalizar(pregunta)
    return bool(
        re.search(
            r"\b(?:como funciona|que es|que son|quienes estan obligados|"
            r"quien esta obligado|en que consiste|concepto|definicion|norma|ley|"
            r"decreto|articulo|informe|oficio|rtf|resolucion|casacion|regimen)\b",
            texto,
        )
    )


def _combinar_recuperaciones(
    corpus: Recuperacion,
    web: Recuperacion | None,
    pregunta: str,
    fecha: date,
    privada: Recuperacion | None = None,
) -> tuple[Recuperacion, bool]:
    """Combina hasta ocho fragmentos y reasigna F1..F8 sin colisiones."""
    temporal = es_pregunta_temporal(pregunta)
    locales = _limpiar_corpus_para_contexto(corpus.fragmentos)
    if temporal:
        locales = [
            fragmento
            for fragmento in locales
            if not _contiene_tabla_de_anios_anteriores(fragmento, fecha)
        ]
    remotos = list(web.fragmentos) if web is not None else []

    if temporal:
        # La web vigente tiene prioridad, pero se reservan dos espacios para
        # normas del corpus cuando ambas fuentes tienen mucha evidencia.
        ordenados = remotos[:6] + locales[:2] + remotos[6:] + locales[2:]
    elif _es_consulta_corpus_primero(pregunta):
        # En conceptos y normas, ninguna fuente web se coloca sobre el corpus.
        ordenados = locales + remotos[:2]
    else:
        # Intercalado: con evidencia suficiente, cuatro corpus + cuatro web.
        ordenados = []
        for indice in range(max(len(locales), len(remotos))):
            if indice < len(locales):
                ordenados.append(locales[indice])
            if indice < len(remotos):
                ordenados.append(remotos[indice])

    # §9.7: el documento propio de esta conversación se considera primero,
    # sin desplazar por completo las fuentes oficiales.
    propios = list(privada.fragmentos) if privada is not None else []
    if propios:
        reserva = min(3, len(propios))
        ordenados = propios[:reserva] + ordenados[: max(0, 8 - reserva)]

    seleccionados = [
        replace(fragmento, fragmento_id=f"F{indice}")
        for indice, fragmento in enumerate(ordenados[:8], 1)
    ]
    if not seleccionados:
        motivo = corpus.motivo_abstencion
        if motivo is None and web is not None:
            motivo = web.motivo_abstencion
        return Recuperacion([], motivo_abstencion=motivo or "SIN_FRAGMENTOS"), temporal

    conflicto = _hay_conflicto(
        [fragmento for fragmento in seleccionados if fragmento.origen != "web"]
    ) or bool(web and web.conflicto)
    return Recuperacion(seleccionados, conflicto=conflicto), temporal


def _reasignar_ids(fragmentos: list[Fragmento]) -> list[Fragmento]:
    return [
        replace(fragmento, fragmento_id=f"F{indice}")
        for indice, fragmento in enumerate(fragmentos, 1)
    ]


def estimar_tokens(*textos: str) -> int:
    """Estimación conservadora y determinista: 3,5 caracteres por token."""
    return math.ceil(sum(len(texto) for texto in textos) / CARACTERES_POR_TOKEN)


def _tokens_prompt_y_respuesta(
    pregunta: str,
    fragmentos: list[Fragmento],
    conflicto: bool,
    fecha: date,
    temporal: bool,
    max_tokens_respuesta: int,
) -> int:
    system, user = construir_prompt(
        pregunta,
        fragmentos,
        conflicto,
        fecha_referencia=fecha,
        temporal=temporal,
    )
    return estimar_tokens(system, user) + max_tokens_respuesta


def recortar_fragmentos_al_presupuesto(
    pregunta: str,
    fragmentos: list[Fragmento],
    conflicto: bool,
    fecha: date,
    temporal: bool,
    *,
    num_ctx: int | None = None,
    max_tokens_respuesta: int | None = None,
) -> list[Fragmento]:
    """Retira los fragmentos de menor score hasta usar menos del 75 % del contexto."""
    contexto = settings.llm_num_ctx if num_ctx is None else num_ctx
    respuesta = (
        settings.llm_max_tokens
        if max_tokens_respuesta is None
        else max_tokens_respuesta
    )
    limite = contexto * FRACCION_MAXIMA_CONTEXTO
    actuales = _reasignar_ids(list(fragmentos))
    while actuales and _tokens_prompt_y_respuesta(
        pregunta,
        actuales,
        conflicto,
        fecha,
        temporal,
        respuesta,
    ) >= limite:
        peor = min(
            range(len(actuales)),
            key=lambda indice: (actuales[indice].score, -indice),
        )
        actuales.pop(peor)
        actuales = _reasignar_ids(actuales)
    return actuales


async def _generar_y_validar(
    pregunta: str,
    fragmentos: list[Fragmento],
    conflicto: bool,
    llm: LLMProvider,
    fecha: date,
    temporal: bool,
) -> dict:
    """Genera y valida con los fragmentos dados; devuelve abstención o extractivo."""
    motivo_error = None
    motivos_fallo: list[str] = []
    for _intento_validacion in range(2):
        system, user = construir_prompt(
            pregunta,
            fragmentos,
            conflicto,
            motivo_error,
            fecha_referencia=fecha,
            temporal=temporal,
        )
        try:
            salida = await _generar_con_reintento_timeout(llm, system, user)
        except ProveedorTimeoutError:
            return _extractivo(fragmentos, "MODELO_TIMEOUT", conflicto)
        except ProveedorNoDisponibleError:
            return _extractivo(fragmentos, "MODELO_NO_DISPONIBLE", conflicto)
        except ProveedorRespuestaInvalidaError as exc:
            # JSON inválido del modelo: se registra el motivo exacto. Nunca se
            # incluye el texto de la pregunta en el log.
            motivo = f"json_invalido: {exc}"
            logger.warning("RAG: modelo invalido; motivo=%s", motivo)
            motivos_fallo.append(motivo)
            motivo_error = str(exc)
            continue

        errores = validar_respuesta(salida, fragmentos, conflicto)
        if errores:
            # Cita inválida: se registra cuál es (índice, fragmento y motivo),
            # sin el texto de la pregunta.
            for error in errores:
                logger.warning("RAG: cita invalida; motivo=%s", error)
                motivos_fallo.append(f"cita_invalida: {error}")
            motivo_error = " ".join(errores)
            continue

        conflicto_final = conflicto or salida["conflicto"]
        if salida["sin_evidencia"]:
            abstencion = _abstencion("EVIDENCIA_BAJA")
            abstencion["respuesta"] = salida["respuesta"]
            # Una abstención no afirma posturas: nunca arrastra el conflicto.
            abstencion["fragmentos_usados"] = [
                _fragmento_resumen(fragmento) for fragmento in fragmentos
            ]
            return abstencion
        return {
            "respuesta": salida["respuesta"],
            "citas": _citas_desde_bd(salida, fragmentos),
            "conflicto": conflicto_final,
            "abstencion": False,
            "motivo_abstencion": None,
            "modo": "redactado",
            "motivo_modo": None,
            "fragmentos_usados": [
                _fragmento_resumen(fragmento) for fragmento in fragmentos
            ],
        }

    # Nunca se devuelve el último texto inválido ni sus supuestas citas.
    logger.warning(
        "RAG: se responde en modo extractivo; motivo=validacion_fallida; "
        "detalle=%s",
        " | ".join(motivos_fallo),
    )
    return _extractivo(fragmentos, "VALIDACION_FALLIDA", conflicto)


async def _responder_con_fragmentos(
    pregunta: str,
    fragmentos: list[Fragmento],
    conflicto: bool,
    llm: LLMProvider,
    fecha: date,
    temporal: bool,
) -> dict:
    """Aplica presupuesto y reintenta una sola vez ante contexto excedido."""
    fragmentos = recortar_fragmentos_al_presupuesto(
        pregunta,
        fragmentos,
        conflicto,
        fecha,
        temporal,
    )
    if not fragmentos:
        return _abstencion("EVIDENCIA_BAJA")

    try:
        return await _generar_y_validar(
            pregunta,
            fragmentos,
            conflicto,
            llm,
            fecha,
            temporal,
        )
    except ProveedorContextoExcedidoError:
        reducidos = _reasignar_ids(fragmentos[: max(1, len(fragmentos) // 2)])

    try:
        return await _generar_y_validar(
            pregunta,
            reducidos,
            conflicto,
            llm,
            fecha,
            temporal,
        )
    except ProveedorContextoExcedidoError:
        return _extractivo(reducidos, "CONTEXTO_EXCEDIDO", conflicto)


def _respuesta_confirmacion(normalizacion: Normalizacion) -> dict:
    """Pide confirmación visible antes de adoptar una corrección dudosa."""
    if normalizacion.sugerencia:
        motivo = "CONFIRMACION_REQUERIDA"
        respuesta = (
            f"¿Quisiste decir «{normalizacion.sugerencia}»? Confirma la "
            "corrección para consultar; no se aplicó automáticamente."
        )
    else:
        motivo = "CONSULTA_NO_ENTENDIDA"
        palabras = ", ".join(normalizacion.no_reconocidas)
        respuesta = (
            f"No se entendió «{palabras}». Reformula la consulta con otras "
            "palabras; no se inventó ninguna equivalencia."
        )
    return {
        "respuesta": respuesta,
        "citas": [],
        "conflicto": False,
        "abstencion": True,
        "motivo_abstencion": motivo,
        "modo": "abstencion",
        "motivo_modo": motivo,
        "fragmentos_usados": [],
        "normalizacion": normalizacion.como_dict(),
    }


async def _calcular_tabla(
    pregunta: str, privada: Recuperacion | None, llm: LLMProvider
) -> dict | None:
    """El LLM propone JSON; pandas ejecuta. Nunca se evalúa código del modelo."""
    if privada is None or not tablas.es_pregunta_tabla(pregunta):
        return None
    esquemas = [
        fragmento.datos
        for fragmento in privada.fragmentos
        if fragmento.datos and fragmento.datos.get("columnas")
    ]
    if not esquemas:
        return None
    try:
        spec = await llm.generate(
            tablas.SISTEMA_SPEC,
            tablas.payload_spec(pregunta, esquemas),
            tablas.TABLA_SPEC_SCHEMA,
        )
    except Exception:
        return None
    columnas = list(
        dict.fromkeys(
            columna
            for esquema in esquemas
            for columna in esquema.get("columnas", [])
        )
    )
    operaciones, error = tablas.validar_spec(spec, columnas)
    if error:
        return {"error": error}
    return tablas.ejecutar_spec(esquemas[0], operaciones)


async def responder(
    pregunta: str,
    fecha_referencia: date | None = None,
    proveedores: ProveedoresRAG | None = None,
    engine: AsyncEngine | None = None,
    min_similarity: float | None = None,
    archivos: ArchivosContexto | None = None,
) -> dict:
    """Normaliza la consulta, consulta fuentes en paralelo y valida las citas."""
    normalizacion = normalizar_consulta(pregunta)
    if normalizacion.requiere_confirmacion:
        # Baja confianza: no se recupera ni se adopta el cambio sin confirmar.
        return _respuesta_confirmacion(normalizacion)
    resultado = await _responder_normalizado(
        normalizacion.texto,
        fecha_referencia,
        proveedores,
        engine,
        min_similarity,
        archivos,
    )
    resultado["normalizacion"] = normalizacion.como_dict()
    return resultado


async def _responder_normalizado(
    pregunta: str,
    fecha_referencia: date | None = None,
    proveedores: ProveedoresRAG | None = None,
    engine: AsyncEngine | None = None,
    min_similarity: float | None = None,
    archivos: ArchivosContexto | None = None,
) -> dict:
    """Flujo RAG con el texto ya normalizado; no vuelve a normalizar."""
    fecha = fecha_referencia or date.today()

    # Enlaces y cronogramas se resuelven antes de crear proveedores o motores:
    # una respuesta directa no debe encolar embeddings ni despertar la GPU.
    directa = await _resolver_directo_si_habilitado(pregunta, fecha)
    if directa is not None and directa.respuesta_directa:
        modo_directo = str(directa.respuesta_directa.get("modo", "enlace"))
        # Una solicitud pura de enlace se responde siempre de forma directa:
        # si no hay enlace suficiente, se informa con las secciones más
        # parecidas sin pasar por el RAG ni por el LLM.
        if modo_directo == "enlace" or not directa.respuesta_directa.get("abstencion"):
            return _respuesta_directa_web(directa.respuesta_directa)

    proveedores = proveedores or ProveedoresRAG(
        crear_llm_provider(), crear_embedding_provider()
    )
    motor_propio = engine is None
    engine = engine or create_async_engine(settings.database_url_rag)
    tareas = [
        recuperar(
            engine,
            pregunta,
            fecha,
            proveedores.embeddings,
            min_similarity,
        ),
        _recuperar_web_si_habilitada(
            pregunta,
            fecha,
            permitir_respuesta_directa=False,
        ),
    ]
    if archivos is not None:
        tareas.append(
            recuperar_privado(
                engine, pregunta, proveedores.embeddings, archivos
            )
        )
    try:
        resultados = await asyncio.gather(*tareas)
    finally:
        if motor_propio:
            await engine.dispose()
    recuperacion_corpus, recuperacion_web = resultados[0], resultados[1]
    recuperacion_privada = resultados[2] if len(resultados) > 2 else None

    if recuperacion_web is not None and recuperacion_web.respuesta_directa:
        return _respuesta_directa_web(recuperacion_web.respuesta_directa)

    recuperacion, temporal = _combinar_recuperaciones(
        recuperacion_corpus, recuperacion_web, pregunta, fecha, recuperacion_privada
    )
    calculo: dict | None = None
    if recuperacion.motivo_abstencion:
        resultado = _abstencion(recuperacion.motivo_abstencion)
    else:
        fragmentos = recuperacion.fragmentos
        pregunta_para_generar = pregunta
        calculo = await _calcular_tabla(
            pregunta, recuperacion_privada, proveedores.llm
        )
        if calculo is not None:
            pregunta_para_generar = (
                f"{pregunta}\n\nRESULTADO_CALCULADO_POR_CODIGO "
                f"(no lo recalcules; solo redacta): "
                f"{json.dumps(calculo, ensure_ascii=False, default=str)}"
            )
        try:
            resultado = await asyncio.wait_for(
                _responder_con_fragmentos(
                    pregunta_para_generar,
                    fragmentos,
                    recuperacion.conflicto,
                    proveedores.llm,
                    fecha,
                    temporal,
                ),
                timeout=TIEMPO_MAXIMO_GENERACION_SEGUNDOS,
            )
        except asyncio.TimeoutError:
            resultado = _extractivo(
                fragmentos, "MODELO_TIMEOUT", recuperacion.conflicto
            )
    if calculo is not None:
        resultado["calculo_tabla"] = calculo

    # Si la intención de enlace existía pero no hubo coincidencia clara, el
    # flujo normal tiene prioridad; solo se conserva la abstención específica
    # cuando el corpus y la web tampoco aportan nada.
    if resultado.get("abstencion") and directa is not None and directa.respuesta_directa:
        return _respuesta_directa_web(directa.respuesta_directa)
    if resultado.get("abstencion"):
        # Abstención con material oficial recuperado: se entrega el literal de
        # esas páginas con su enlace en vez de un «no encontré» seco.
        parcial = _respuesta_con_fuentes_oficiales(recuperacion.fragmentos)
        if parcial is not None:
            return parcial
    return resultado
