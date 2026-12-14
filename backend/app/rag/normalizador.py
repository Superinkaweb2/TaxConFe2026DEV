"""Normalización de consultas en cuatro capas, sin IA ni llamadas externas.

Capas ordenadas:
1. Determinista: minúsculas/tildes para comparar y separación de palabras
   pegadas con vocabulario frecuente (por ejemplo ``coneste`` -> ``con este``).
2. Diccionario aprobado en ``corpus/normalizacion.yaml`` (por ejemplo
   ``lwy -> ley``, ``lonk -> link``, ``delarscion -> declaración``).
3. Similitud acotada con ``difflib.SequenceMatcher`` únicamente contra el
   vocabulario tributario cerrado y con umbral alto configurable.
4. Baja confianza: no se adopta el cambio; se devuelve una sugerencia para
   confirmación visible (``¿Quisiste decir…?``) o se informa que no se entendió.

Las palabras desconocidas se registran como candidatas (solo el término, sin
el texto completo de la consulta) y nunca se incorporan automáticamente al
diccionario.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import yaml

from app.core.config import REPO_ROOT, settings

LOGGER = logging.getLogger(__name__)

RUTA_NORMALIZACION_DEFAULT = REPO_ROOT / "corpus" / "normalizacion.yaml"
TOKEN_RE = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+")
LONGITUD_MINIMA_CANDIDATA = 4
LONGITUD_MINIMA_SIMILITUD = 5
LONGITUD_MINIMA_PEGADA = 6
MAX_PIEZAS_PEGADAS = 4
MARGEN_MINIMO_SIMILITUD = 0.03

# Vocabulario frecuente y funcional para separar palabras pegadas y evitar
# marcar como desconocidas palabras corrientes de una consulta.
PALABRAS_FRECUENTES = frozenset(
    """
    a al algo algun alguna algunos algunas ante antes aqui asi aun bien cada como
    con contra cual cuales cuando de del desde donde dos el ella ellas ellos en
    entre era eres es esa esas ese eso esos esta estas este esto estos favor fue
    ha han has hasta hay hola la las le les lo los mas me mi mis mucho muy no nos
    o os para pero poco por porque que quien quienes se sea segun ser si sin sobre
    son su sus tal tambien te tener tiene tienen todo todos tu tus un una unas uno
    unos y ya
    dame dime di buenas tardes noches gracias necesito quisiera quiero saber
    consulta consultar consulto pregunta preguntar ayuda ayudame mostrar muestra
    ensenar indica indicame decir explica explicar obtener ver revisar buscar
    encontrar descargar llenar presentar declarar pagar sacar tramitar hacer hago
    haces hace hacerlo puedo puedes podrias debo debes debe tengo tienes existe
    existen corresponde significa sirve funciona pasa cuesta vale cuanto cuanta
    cuantos cuantas adonde porque
    pagina paginas web webs sitio sitios seccion secciones apartado enlace enlaces
    link links url urls hipervinculo hipervinculos informacion contacto telefono
    direccion oficina oficinas atencion horario horarios libro reclamaciones
    reclamo queja sugerencia denuncia denuncias noticias noticia institucional
    institucion quienes somos nosotros mision vision funciones organigrama
    autoridades directorio preguntas frecuentes tutorial tutoriales video videos
    guia guias manual manuales formato formatos modelo modelos calendario
    cronograma vencimiento vencimientos fecha fechas plazo plazos mes ano anos dia
    dias semana periodo periodos mensual anual hoy actual este proximo ultimo
    primero segundo hola
    """.split()
)


def _sin_tildes(texto: str) -> str:
    return "".join(
        caracter
        for caracter in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(caracter) != "Mn"
    )


def _normalizar_token(token: str) -> str:
    return _sin_tildes(token).strip()


def _ruta_normalizacion() -> Path:
    return RUTA_NORMALIZACION_DEFAULT


@dataclass(frozen=True)
class _Diccionario:
    reemplazos: dict[str, str]
    sinonimos_enlace: tuple[str, ...]
    vocabulario: tuple[tuple[str, str], ...]

    @property
    def vocabulario_normalizado(self) -> frozenset[str]:
        return frozenset(normalizado for normalizado, _ in self.vocabulario)

    @property
    def reemplazos_normalizados(self) -> frozenset[str]:
        return frozenset(_normalizar_token(valor) for valor in self.reemplazos.values())


@lru_cache(maxsize=1)
def _diccionario() -> _Diccionario:
    try:
        crudo = yaml.safe_load(_ruta_normalizacion().read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        crudo = {}
    if not isinstance(crudo, dict):
        crudo = {}

    reemplazos: dict[str, str] = {}
    entradas = crudo.get("reemplazos") or {}
    if isinstance(entradas, dict):
        for clave, valor in entradas.items():
            if not isinstance(clave, str) or not isinstance(valor, str):
                continue
            clave_norm = _normalizar_token(clave.strip())
            valor_limpio = valor.strip()
            if clave_norm and valor_limpio:
                reemplazos[clave_norm] = valor_limpio

    sinonimos: list[str] = []
    crudos_sinonimos = crudo.get("sinonimos_enlace") or []
    if isinstance(crudos_sinonimos, list):
        for valor in crudos_sinonimos:
            if isinstance(valor, str) and valor.strip():
                sinonimos.append(_normalizar_token(valor.strip()))
    if not sinonimos:
        sinonimos = ["link", "enlace", "url", "hipervinculo", "pagina", "web"]

    vocabulario: list[tuple[str, str]] = []
    vistos: set[str] = set()
    crudos_vocabulario = crudo.get("vocabulario_tributario") or []
    if isinstance(crudos_vocabulario, list):
        for valor in crudos_vocabulario:
            if not isinstance(valor, str) or not valor.strip():
                continue
            normalizado = _normalizar_token(valor.strip())
            if not normalizado or normalizado in vistos:
                continue
            vistos.add(normalizado)
            vocabulario.append((normalizado, valor.strip().lower()))

    return _Diccionario(
        reemplazos=reemplazos,
        sinonimos_enlace=tuple(dict.fromkeys(sinonimos)),
        vocabulario=tuple(vocabulario),
    )


def sinonimos_enlace() -> tuple[str, ...]:
    """Sinónimos normalizados aceptados para pedir un enlace."""
    return _diccionario().sinonimos_enlace


def recargar_diccionario() -> None:
    """Limpia la caché del diccionario (útil si se recarga el YAML)."""
    _diccionario.cache_clear()


@dataclass(frozen=True)
class Normalizacion:
    original: str
    texto: str
    normalizado: str
    cambio: bool
    confianza: str
    requiere_confirmacion: bool
    sugerencia: str | None
    no_reconocidas: tuple[str, ...]
    candidatas: tuple[str, ...]
    mostrar_entendimiento: bool

    def como_dict(self) -> dict:
        return {
            "texto_entendido": self.texto,
            "mostrar_entendimiento": self.mostrar_entendimiento,
            "confianza": self.confianza,
            "cambio": self.cambio,
            "requiere_confirmacion": self.requiere_confirmacion,
            "sugerencia": self.sugerencia,
            "no_reconocidas": list(self.no_reconocidas),
            "candidatas": list(self.candidatas),
        }


def _vocabulario_conocido(dic: _Diccionario) -> tuple[set[str], set[str]]:
    frecuentes = {_normalizar_token(palabra) for palabra in PALABRAS_FRECUENTES}
    vocabulario = set(dic.vocabulario_normalizado)
    conocidas = frecuentes | vocabulario | set(dic.reemplazos) | set(
        dic.reemplazos_normalizados
    ) | set(dic.sinonimos_enlace)
    return conocidas, vocabulario


def _dividir_pegada(token: str, conocidas: set[str]) -> list[str] | None:
    """Divide un token desconocido en palabras conocidas, sin ambigüedad."""
    if len(token) < LONGITUD_MINIMA_PEGADA or not token.isalpha():
        return None
    if token in conocidas:
        return None
    n = len(token)
    mejor: list[list[str] | None] = [None] * (n + 1)
    mejor[0] = []
    for fin in range(1, n + 1):
        for inicio in range(fin - 2, -1, -1):
            pieza = token[inicio:fin]
            if len(pieza) < 2 or pieza not in conocidas:
                continue
            anterior = mejor[inicio]
            if anterior is None:
                continue
            candidato = anterior + [pieza]
            if len(candidato) > MAX_PIEZAS_PEGADAS:
                continue
            if mejor[fin] is None or len(candidato) < len(mejor[fin]):
                mejor[fin] = candidato
    resultado = mejor[n]
    if resultado is not None and len(resultado) >= 2:
        return resultado
    return None


def _mejor_similar(
    token: str,
    vocabulario: tuple[tuple[str, str], ...],
    umbral: float,
) -> str | None:
    """Devuelve el término del vocabulario cerrado si la coincidencia es alta."""
    if (
        len(token) < LONGITUD_MINIMA_SIMILITUD
        or not token.isalpha()
        or not vocabulario
    ):
        return None
    ratios: list[tuple[float, str, str]] = []
    for normalizado, display in vocabulario:
        ratio = SequenceMatcher(None, token, normalizado).ratio()
        ratios.append((ratio, normalizado, display))
    ratios.sort(key=lambda item: (-item[0], item[1]))
    mejor = ratios[0]
    if mejor[0] < umbral:
        return None
    if len(ratios) > 1 and mejor[0] - ratios[1][0] < MARGEN_MINIMO_SIMILITUD:
        return None
    return mejor[2]


def normalizar_consulta(pregunta: str) -> Normalizacion:
    """Aplica las cuatro capas de normalización y devuelve el resultado."""
    original = re.sub(r"\s+", " ", (pregunta or "").strip())
    if not original:
        return Normalizacion(
            original="",
            texto="",
            normalizado="",
            cambio=False,
            confianza="alta",
            requiere_confirmacion=False,
            sugerencia=None,
            no_reconocidas=(),
            candidatas=(),
            mostrar_entendimiento=False,
        )

    dic = _diccionario()
    conocidas, vocabulario_tributario = _vocabulario_conocido(dic)
    umbral = float(settings.normalizacion_umbral_similitud)

    salida_base: list[str] = []
    salida_sugerida: list[str] = []
    cambios: list[tuple[str, str]] = []
    sugerencias: list[tuple[str, str]] = []
    candidatas: list[str] = []
    no_reconocidas: list[str] = []
    vistos_candidatas: set[str] = set()
    vistos_no_reconocidas: set[str] = set()
    total_tokens = 0
    conocidos_tributarios = 0
    pos = 0

    for coincidencia in TOKEN_RE.finditer(original):
        salida_base.append(original[pos : coincidencia.start()])
        salida_sugerida.append(original[pos : coincidencia.start()])
        token = coincidencia.group(0)
        normalizado = _normalizar_token(token)
        total_tokens += 1

        # Capa 1: separar palabras pegadas (solo tokens desconocidos).
        if normalizado not in conocidas and normalizado.isalpha():
            piezas = _dividir_pegada(normalizado, conocidas)
            if piezas:
                reemplazo = " ".join(piezas)
                salida_base.append(reemplazo)
                salida_sugerida.append(reemplazo)
                cambios.append((token, reemplazo))
                if any(pieza in vocabulario_tributario for pieza in piezas):
                    conocidos_tributarios += 1
                pos = coincidencia.end()
                continue

        # Capa 2: diccionario aprobado.
        if normalizado in dic.reemplazos:
            reemplazo = dic.reemplazos[normalizado]
            salida_base.append(reemplazo)
            salida_sugerida.append(reemplazo)
            cambios.append((token, reemplazo))
            if _normalizar_token(reemplazo) in vocabulario_tributario or (
                _normalizar_token(reemplazo) in dic.reemplazos_normalizados
            ):
                conocidos_tributarios += 1
            pos = coincidencia.end()
            continue

        if normalizado in conocidas:
            salida_base.append(token)
            salida_sugerida.append(token)
            if normalizado in vocabulario_tributario:
                conocidos_tributarios += 1
            pos = coincidencia.end()
            continue

        if normalizado.isdigit():
            salida_base.append(token)
            salida_sugerida.append(token)
            pos = coincidencia.end()
            continue

        # Token desconocido: candidato para revisión (solo el término).
        if (
            len(normalizado) >= LONGITUD_MINIMA_CANDIDATA
            and normalizado not in vistos_candidatas
        ):
            vistos_candidatas.add(normalizado)
            candidatas.append(normalizado)

        # Capa 3: similitud acotada contra vocabulario tributario cerrado.
        sugerencia = _mejor_similar(normalizado, dic.vocabulario, umbral)
        if sugerencia is not None:
            salida_base.append(token)
            salida_sugerida.append(sugerencia)
            sugerencias.append((token, sugerencia))
            if _normalizar_token(sugerencia) in vocabulario_tributario:
                conocidos_tributarios += 1
        else:
            salida_base.append(token)
            salida_sugerida.append(token)
            if (
                len(normalizado) >= LONGITUD_MINIMA_CANDIDATA
                and normalizado not in vistos_no_reconocidas
            ):
                vistos_no_reconocidas.add(normalizado)
                no_reconocidas.append(normalizado)
        pos = coincidencia.end()

    salida_base.append(original[pos:])
    salida_sugerida.append(original[pos:])
    texto_base = "".join(salida_base)
    texto_sugerido = "".join(salida_sugerida)

    # Capa 4: baja confianza. La sugerencia no se adopta hasta confirmación.
    consulta_irreconocible = (
        not sugerencias
        and bool(no_reconocidas)
        and conocidos_tributarios == 0
        and total_tokens <= 3
    )
    requiere_confirmacion = bool(sugerencias) or consulta_irreconocible
    if candidatas:
        LOGGER.info(
            "normalizacion_candidatas terminos=%s", ",".join(candidatas)
        )
    cambio = bool(cambios)
    return Normalizacion(
        original=original,
        texto=texto_base,
        normalizado=_normalizar_token(texto_base),
        cambio=cambio,
        confianza="baja" if requiere_confirmacion else "alta",
        requiere_confirmacion=requiere_confirmacion,
        sugerencia=texto_sugerido if sugerencias else None,
        no_reconocidas=tuple(no_reconocidas),
        candidatas=tuple(candidatas),
        mostrar_entendimiento=cambio or (requiere_confirmacion and bool(sugerencias)),
    )
