"""Integridad de la batería copiada del Excel y de su informe (T5.1)."""

from datetime import date

import openpyxl
import yaml

from app.core.config import REPO_ROOT
from scripts.evaluar_excel import ResultadoCaso, construir_informe
from scripts.importar_fuentes import clave_url, normalizar_url

CAMPOS = {"n", "pregunta", "respuesta_esperada", "enlace", "fuente"}


def _filas_verificadas_excel() -> list[dict]:
    libro = openpyxl.load_workbook(
        REPO_ROOT / "docs" / "bateria_consultas_ff.xlsx",
        data_only=True,
        read_only=True,
    )
    try:
        filas = list(libro["Batería"].iter_rows(values_only=True))
        columnas = {str(valor).strip(): indice for indice, valor in enumerate(filas[0])}
        return [
            {
                "n": valores[0],
                "pregunta": valores[columnas["Consulta (caso)"]],
                "respuesta_esperada": valores[columnas["Respuesta esperada"]],
                "enlace": valores[columnas["Enlace"]],
            }
            for valores in filas[1:]
            if valores[columnas["Estado"]] == "Verificada en fuente oficial"
        ]
    finally:
        libro.close()


def test_yaml_reproduce_el_excel_y_enlaza_archivos_reales() -> None:
    ruta = REPO_ROOT / "backend" / "app" / "tests" / "excel_gerente.yaml"
    casos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    esperados = _filas_verificadas_excel()

    assert len(casos) == len(esperados) == 82
    assert sum(caso["fuente"] != "sin_fuente" for caso in casos) == 66
    assert sum(caso["fuente"] == "sin_fuente" for caso in casos) == 16
    for caso, esperado in zip(casos, esperados, strict=True):
        assert set(caso) == CAMPOS
        assert {campo: caso[campo] for campo in esperado} == esperado
        if caso["fuente"] == "sin_fuente":
            continue
        archivo = REPO_ROOT / "corpus" / "oficial" / caso["fuente"]
        assert archivo.is_file(), archivo
        meta_path = archivo.with_suffix(".meta.yaml")
        if not meta_path.exists():
            meta_path = archivo.with_suffix(archivo.suffix + ".meta.yaml")
        meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        assert clave_url(normalizar_url(meta["url_oficial"])) == clave_url(
            normalizar_url(caso["enlace"])
        )


def test_informe_cuenta_aciertos_posiciones_y_sin_fuente() -> None:
    casos = [
        {
            "n": 10,
            "pregunta": "Pregunta con fuente",
            "respuesta_esperada": "Respuesta",
            "enlace": "https://example.test/fuente",
            "fuente": "fuente.pdf",
        },
        {
            "n": 11,
            "pregunta": "Pregunta sin fuente",
            "respuesta_esperada": "Respuesta",
            "enlace": "https://example.test/ausente",
            "fuente": "sin_fuente",
        },
    ]
    resultados = [
        ResultadoCaso(n=10, fuente="fuente.pdf", posicion=3),
        ResultadoCaso(
            n=11,
            fuente="sin_fuente",
            motivo="No hay una fuente ingestada para el enlace.",
        ),
    ]

    informe = construir_informe(casos, resultados, date(2026, 12, 10))

    assert "Aciertos: 1/1 = 100.00%" in informe
    assert "Fallos con fuente: 0" in informe
    assert "10  ACIERTO" in informe
    assert "  3  fuente.pdf" in informe
    assert "11  SIN FUENTE" in informe
