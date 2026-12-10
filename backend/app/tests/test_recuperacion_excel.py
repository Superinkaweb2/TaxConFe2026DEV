"""Regresiones de selección y vigencia para la medición del Excel (T5.1)."""

from dataclasses import replace
from datetime import date
from uuid import UUID

from app.rag.retrieve import (
    Fragmento,
    _seleccionar_para_contexto,
    _vigente,
)


def _fragmento(numero: int, nivel: int, score: float) -> Fragmento:
    return Fragmento(
        id=numero,
        fragmento_id="",
        fuente_id=UUID(int=numero),
        nivel=nivel,
        tipo="norma",
        titulo=f"Fuente {numero}",
        numero=None,
        sigla=None,
        referencia=None,
        texto=f"Texto {numero}",
        url_oficial=None,
        es_prueba=True,
        tema=None,
        postura=None,
        vigente_desde=None,
        vigente_hasta=None,
        score=score,
        similitud=None,
        coincidencia_lexica=True,
    )


def test_seleccion_recorta_por_relevancia_y_nivel_solo_presenta() -> None:
    candidatos = [
        *[_fragmento(numero, 1, numero / 100) for numero in range(1, 8)],
        _fragmento(8, 2, 1.0),
        _fragmento(9, 1, 0.001),
    ]

    seleccion = _seleccionar_para_contexto(candidatos)

    assert len(seleccion) == 8
    assert 9 not in {item.id for item in seleccion}
    assert 8 in {item.id for item in seleccion}
    assert {item.id for item in seleccion} == set(range(1, 9))
    assert [item.fragmento_id for item in seleccion] == [
        f"F{numero}" for numero in range(1, 9)
    ]
    assert [item.nivel for item in seleccion] == [1] * 7 + [2]
    assert seleccion[-1].score == 1.0


def test_vigente_desde_opcional_no_excluye_la_fuente() -> None:
    fragmento = _fragmento(1, 2, 0.5)
    fecha = date(2026, 12, 10)

    assert _vigente(fragmento, fecha)
    assert not _vigente(
        replace(fragmento, vigente_desde=date(2027, 1, 1)), fecha
    )
    assert not _vigente(
        replace(fragmento, vigente_hasta=date(2026, 12, 10)), fecha
    )
