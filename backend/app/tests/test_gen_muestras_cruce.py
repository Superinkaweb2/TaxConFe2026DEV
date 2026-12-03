"""T2.6: generador determinista de muestras de cruce + comparacion con esperado."""

from __future__ import annotations

import json
from pathlib import Path

from app.engine.ruc import ruc_valido
from app.ingestion.contanet import ContanetImporter
from app.ingestion.sire_rce import SIRE_RCEImporter
from scripts.gen_muestras_cruce import (
    RUC_DIGITO_INVALIDO,
    find_discrepancias,
    gen_muestras_cruce,
)


def test_generador_determinista_y_discrepancias_esperadas(tmp_path: Path) -> None:
    output = tmp_path / "cruce"

    esperado = gen_muestras_cruce(output)
    # segunda ejecucion en otro directorio: misma salida
    output2 = tmp_path / "cruce2"
    esperado2 = gen_muestras_cruce(output2)
    assert esperado == esperado2

    # determinista byte a byte para TXT/JSON; Excel se compara semanticamente
    assert (output / "compras_rce.txt").read_bytes() == (output2 / "compras_rce.txt").read_bytes()
    assert (output / "esperado.json").read_bytes() == (output2 / "esperado.json").read_bytes()

    with (output / "compras_rce.txt").open("rb") as file:
        sire = SIRE_RCEImporter().parse(file)
    with (output / "compras_contanet.xlsx").open("rb") as file:
        contanet = ContanetImporter().parse(file)

    # Ambos parsers T2.5 aceptan los archivos generados
    assert sire.errores == []
    assert contanet.errores == []

    esperado_discrepancias = json.loads((output / "esperado.json").read_text(encoding="utf-8"))["discrepancias"]
    actual = find_discrepancias(sire, contanet)

    assert actual == esperado_discrepancias
    assert len(esperado_discrepancias) == 9
    tipos = {item["tipo"] for item in esperado_discrepancias}
    assert {
        "sire_sin_contanet",
        "contanet_sin_sire",
        "importe_distinto",
        "duplicada",
        "ruc_no_habido",
        "ruc_invalido",
    } <= tipos

    # Todos los RUC quedan válidos salvo el caso deliberado.
    invalidos = {
        row.ruc_contraparte
        for row in [*sire, *contanet]
        if row.ruc_contraparte and not ruc_valido(row.ruc_contraparte)
    }
    assert invalidos == {RUC_DIGITO_INVALIDO}

    # 25 facturas base comunes + discrepancias construidas
    assert esperado["facturas_base"] == 25
    assert esperado["total_discrepancias"] == 9
