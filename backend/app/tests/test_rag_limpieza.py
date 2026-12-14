"""Limpieza determinista de navegación web y de corpus antiguo en consulta."""

from datetime import date
from uuid import UUID

import pytest

from app.rag.limpieza import (
    empieza_con_boilerplate,
    limpiar_fragmento_web,
    limpiar_texto_web,
)
from app.rag.retrieve import Fragmento, Recuperacion
from app.rag.service import _combinar_recuperaciones
from app.rag.web import _fragmentos_pagina


MENU = """Pasar al contenido principal

Menu top

-
Centro de Servicios Virtual

-
Chat SUNAT

-
Libro de Reclamaciones

Cronograma

×
Cerrar

Cronograma Renta Anual 2024

0

26/03/2025

Cerrar

Buscar

-
Personas

-
Empresas

Toggle submenu

-
Régimen de Retenciones del IGV

Footer menu

Atención al Contribuyente"""

CONTENIDO = (
    "Este contenido ficticio de prueba explica el régimen de retenciones del "
    "IGV con una oración completa que debe conservarse para la consulta."
)
PAGINA_CON_CONTENIDO = MENU.replace(
    "\n\nFooter menu", f"\n\n{CONTENIDO}\n\nFooter menu"
)


def _fragmento(numero: int, texto: str) -> Fragmento:
    return Fragmento(
        id=numero,
        fragmento_id=f"F{numero}",
        fuente_id=UUID("00000000-0000-4000-8000-000000000001"),
        nivel=1,
        tipo="norma",
        titulo="Fuente ficticia de prueba",
        numero=None,
        sigla=None,
        referencia="Prueba",
        texto=texto,
        url_oficial="https://www.sunat.gob.pe/prueba",
        es_prueba=True,
        tema="prueba",
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=3.0 - numero / 10,
        similitud=None,
        coincidencia_lexica=True,
    )


def test_limpia_menu_cabecera_cronograma_y_pie_conservando_contenido() -> None:
    limpio = limpiar_texto_web(PAGINA_CON_CONTENIDO)

    assert CONTENIDO in limpio
    assert "Pasar al contenido principal" not in limpio
    assert "Menu top" not in limpio
    assert "Toggle submenu" not in limpio
    assert "26/03/2025" not in limpio
    assert "Atención al Contribuyente" not in limpio


def test_bloque_con_alta_densidad_de_enlaces_se_descarta() -> None:
    enlaces = (
        "[Personas](https://www.sunat.gob.pe/personas) "
        "[Empresas](https://www.sunat.gob.pe/empresas) "
        "[RUC](https://www.sunat.gob.pe/ruc)"
    )

    limpio = limpiar_texto_web(f"{enlaces}\n\n{CONTENIDO}")

    assert limpio == CONTENIDO


def test_fragmentos_web_descartan_menu_y_conservan_contenido() -> None:
    solo_menu = _fragmentos_pagina(
        url="https://www.sunat.gob.pe/menu",
        titulo="Menú",
        texto=MENU,
        pregunta="¿Cómo funciona el régimen de retenciones del IGV?",
        inicio_id=1,
    )
    con_contenido = _fragmentos_pagina(
        url="https://www.sunat.gob.pe/retenciones",
        titulo="Retenciones",
        texto=PAGINA_CON_CONTENIDO,
        pregunta="¿Cómo funciona el régimen de retenciones del IGV?",
        inicio_id=1,
    )

    assert solo_menu == []
    assert con_contenido
    texto = "\n".join(fragmento.texto for fragmento in con_contenido)
    assert CONTENIDO in texto
    assert "Menu top" not in texto
    assert "Cronograma Renta Anual" not in texto


def test_fragmento_mayormente_menu_queda_vacio() -> None:
    assert limpiar_fragmento_web(f"{MENU}\n\nIGV e ISC") == ""


@pytest.mark.parametrize(
    "prefijo",
    [
        "Pasar al contenido principal\n\nMenu top",
        "Menu top\n\nPersonas",
        "Cronograma × Cerrar Cronograma Renta Anual 2024",
    ],
)
def test_reconoce_boilerplate_de_corpus_antiguo(prefijo: str) -> None:
    assert empieza_con_boilerplate(prefijo)


def test_corpus_antiguo_se_limpia_en_consulta_sin_tocar_otros_fragmentos() -> None:
    boilerplate = (
        "Pasar al contenido principal\n\nMenu top\n\n"
        "-\nPersonas\n\n-\nEmpresas\n\n-\nRUC"
    )
    sucio = _fragmento(1, f"{boilerplate}\n\n{CONTENIDO}")
    solo_menu = _fragmento(2, boilerplate)
    normal = _fragmento(3, "Fragmento ordinario del corpus que no se reescribe.")

    recuperacion, temporal = _combinar_recuperaciones(
        Recuperacion([sucio, solo_menu, normal]),
        None,
        "¿Cómo funciona el régimen de retenciones del IGV?",
        date(2026, 12, 14),
    )

    assert temporal is False
    assert len(recuperacion.fragmentos) == 2
    assert recuperacion.fragmentos[0].texto == CONTENIDO
    assert recuperacion.fragmentos[1].texto == normal.texto
    # El objeto recuperado de la base no se muta ni se reingesta.
    assert sucio.texto.startswith("Pasar al contenido principal")
