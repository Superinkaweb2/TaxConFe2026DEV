"""Generador determinista de muestras de cruce SIRE vs Contanet.

Solo datos ficticios. Por defecto escribe `muestras/cruce/`; `muestras/` esta ignorado por git.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from openpyxl import Workbook

from app.core.config import settings
from app.engine.ruc import ruc_con_digito_verificador, ruc_valido
from app.ingestion.models import NormalizedComprobante

# Permite `python backend/scripts/gen_muestras_cruce.py`.
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

SEED = 202611
ANIO_MES = "202611"
EMPRESA_RUC = "20609988771"
EMPRESA_RAZON_SOCIAL = "COMERCIALIZADORA ANDINA SUPERINKA S.A.C."
# RUC ficticio con checksum válido, usado para el caso "no habido".
RUC_NO_HABIDO = ruc_con_digito_verificador("2099999999")
# 20100047218 es válido; se altera el último dígito para el caso inválido.
RUC_DIGITO_INVALIDO = "20100047219"
CENT = Decimal("0.01")
ZERO = Decimal("0.00")


@dataclass(frozen=True)
class Factura:
    key: str
    ruc_contraparte: str
    serie: str
    numero: str
    fecha_emision: date
    base_gravada: Decimal
    igv: Decimal
    total: Decimal
    razon_social_contraparte: str
    tipo_cp: str = "01"


def _money(value: Decimal) -> str:
    return format(value.quantize(CENT, rounding=ROUND_HALF_UP), ".2f")


def _factura(ruc: str, serie: str, numero: int, base: Decimal, fecha: date, razon: str, tipo_cp: str = "01") -> Factura:
    igv = (base * settings.igv_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    numero_str = str(numero)
    key = "|".join([ruc, tipo_cp, serie, numero_str])
    return Factura(
        key=key,
        ruc_contraparte=ruc,
        serie=serie,
        numero=numero_str,
        fecha_emision=fecha,
        base_gravada=base,
        igv=igv,
        total=base + igv,
        razon_social_contraparte=razon,
        tipo_cp=tipo_cp,
    )


def _base_facturas(seed: int) -> list[Factura]:
    rng = random.Random(seed)
    start = date(2026, 11, 1)
    facturas: list[Factura] = []
    for index in range(1, 26):
        # 10 primeros dígitos + dígito verificador módulo 11.
        ruc = ruc_con_digito_verificador(f"205000000{index:02d}"[:10])
        base = Decimal(100 + index * 7 + rng.randint(0, 9)).quantize(CENT)
        facturas.append(
            _factura(
                ruc=ruc,
                serie="F001",
                numero=index,
                base=base,
                fecha=start + timedelta(days=index - 1),
                razon=f"PROVEEDOR PRUEBA {index} S.A.C.",
            )
        )
    return facturas


def _copy(factura: Factura, **changes) -> Factura:
    data = {
        "key": factura.key,
        "ruc_contraparte": factura.ruc_contraparte,
        "serie": factura.serie,
        "numero": factura.numero,
        "fecha_emision": factura.fecha_emision,
        "base_gravada": factura.base_gravada,
        "igv": factura.igv,
        "total": factura.total,
        "razon_social_contraparte": factura.razon_social_contraparte,
        "tipo_cp": factura.tipo_cp,
    }
    data.update(changes)
    return Factura(**data)


def _rce_line(factura: Factura, *, importe_extra: Decimal = ZERO) -> str:
    base = factura.base_gravada + importe_extra
    igv = factura.igv + (importe_extra * settings.igv_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    total = base + igv
    numero = factura.numero.zfill(8)
    fecha = factura.fecha_emision.strftime("%d/%m/%Y")
    fields = [
        EMPRESA_RUC,
        EMPRESA_RAZON_SOCIAL,
        ANIO_MES,
        f"{factura.ruc_contraparte}{factura.tipo_cp}{factura.serie}{numero}",
        fecha,
        "",
        factura.tipo_cp,
        factura.serie,
        numero,
        "",
        "6",
        factura.ruc_contraparte,
        factura.razon_social_contraparte,
        _money(base),
        _money(igv),
        "0.00",  # base no gravada
        "0.00",  # isc
        "0.00",
        "0.00",
        "0.00",
        "0.00",
        "0.00",
        "0.00",
        "0.00",  # otros
        _money(total),
        "PEN",
        "1.000",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "0.00",  # detraccion
        "",
        "",
        "",
        "",
        "1",
        "",
    ]
    return "|".join(fields)


def _contanet_row(factura: Factura, index: int, *, importe_extra: Decimal = ZERO) -> list[str]:
    base = factura.base_gravada + importe_extra
    igv = factura.igv + (importe_extra * settings.igv_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    total = base + igv
    fecha = factura.fecha_emision.strftime("%d/%m/%Y")
    return [
        ANIO_MES,
        f"C{index:05d}",
        fecha,
        fecha,
        factura.tipo_cp,
        factura.serie,
        factura.numero,
        "6",
        factura.ruc_contraparte,
        factura.razon_social_contraparte,
        _money(base),
        _money(igv),
        "0.00",
        "0.00",
        _money(total),
        "PEN",
        "1.000",
        "1",
    ]


def _importe(row: NormalizedComprobante) -> tuple[Decimal, Decimal, Decimal]:
    return (
        row.base_gravada or ZERO,
        row.igv or ZERO,
        row.total or ZERO,
    )


def find_discrepancias(
    sire: list[NormalizedComprobante], contanet: list[NormalizedComprobante]
) -> list[dict[str, str]]:
    """Recalcula discrepancias con el mismo `tipo`/`clave` que esperado.json."""
    sire_by_key: dict[str, list[NormalizedComprobante]] = {}
    contanet_by_key: dict[str, list[NormalizedComprobante]] = {}
    for row in sire:
        sire_by_key.setdefault(row.clave_cruce, []).append(row)
    for row in contanet:
        contanet_by_key.setdefault(row.clave_cruce, []).append(row)

    sire_keys = set(sire_by_key)
    contanet_keys = set(contanet_by_key)
    discrepancias: list[dict[str, str]] = []

    for key in sire_keys - contanet_keys:
        discrepancias.append({"tipo": "sire_sin_contanet", "clave": key})
    for key in contanet_keys - sire_keys:
        discrepancias.append({"tipo": "contanet_sin_sire", "clave": key})

    for key in sire_keys & contanet_keys:
        if _importe(sire_by_key[key][0]) != _importe(contanet_by_key[key][0]):
            discrepancias.append({"tipo": "importe_distinto", "clave": key})

    for origen, source in (("RCE", sire_by_key), ("ERP", contanet_by_key)):
        for key, rows in source.items():
            if len(rows) > 1:
                discrepancias.append({"tipo": "duplicada", "clave": key, "origen": origen})

    for key in sire_keys | contanet_keys:
        rows = sire_by_key.get(key, []) + contanet_by_key.get(key, [])
        if any(row.ruc_contraparte == RUC_NO_HABIDO for row in rows):
            discrepancias.append({"tipo": "ruc_no_habido", "clave": key})
        if any(row.ruc_contraparte and not ruc_valido(row.ruc_contraparte) for row in rows):
            discrepancias.append({"tipo": "ruc_invalido", "clave": key})

    return sorted(
        discrepancias,
        key=lambda item: (item["tipo"], item["clave"], item.get("origen", "")),
    )


CONTANET_HEADERS = [
    "PERIODO",
    "CUO",
    "FECHA_EMISION",
    "FECHA_VCTO",
    "TIPO_CP",
    "SERIE",
    "NUMERO",
    "TIPO_DOC_PROV",
    "RUC_PROV",
    "RAZON_SOCIAL_PROV",
    "BASE_IMPONIBLE",
    "IGV",
    "INAFECTO_EXONERADO",
    "OTROS_TRIBUTOS",
    "TOTAL",
    "MONEDA",
    "TIPO_CAMBIO",
    "ESTADO",
]


def gen_muestras_cruce(output_dir: str | Path, *, seed: int = SEED) -> dict:
    """Genera RCE TXT, Contanet XLSX y esperado.json; devuelve `esperado`."""
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    base_facturas = _base_facturas(seed)
    sire = list(base_facturas)
    contanet = list(base_facturas)
    discrepancias: list[dict[str, str]] = []

    # 2 en SIRE pero no en Contanet
    for factura in base_facturas[18:20]:
        contanet.remove(factura)
        discrepancias.append({"tipo": "sire_sin_contanet", "clave": factura.key})

    # 2 en Contanet pero no en SIRE
    for numero in (9001, 9002):
        ruc = ruc_con_digito_verificador(f"205000{numero:05d}"[:10])
        extra = _factura(
            ruc=ruc,
            serie="F901",
            numero=numero,
            base=Decimal("123.45"),
            fecha=date(2026, 11, 15),
            razon="CONTANET SIN SIRE S.A.C.",
        )
        contanet.append(extra)
        discrepancias.append({"tipo": "contanet_sin_sire", "clave": extra.key})

    # 2 con importe distinto: se conserva la clave, se cambia el SIRE.
    for factura in base_facturas[4:6]:
        index = sire.index(factura)
        sire[index] = _copy(factura, base_gravada=factura.base_gravada + Decimal("10.00"), igv=factura.igv + Decimal("1.80"), total=factura.total + Decimal("11.80"))
        discrepancias.append({"tipo": "importe_distinto", "clave": factura.key})

    # 1 duplicada: misma clave dos veces en SIRE.
    factura_duplicada = sire[6]
    sire.append(factura_duplicada)
    discrepancias.append({"tipo": "duplicada", "clave": factura_duplicada.key, "origen": "RCE"})

    # 1 con RUC de proveedor no habido: misma factura, RUC inexistente en ambos.
    factura_ruc = sire[7]
    index_sire = sire.index(factura_ruc)
    nueva_ruc_key = "|".join([RUC_NO_HABIDO, factura_ruc.tipo_cp, factura_ruc.serie, factura_ruc.numero])
    nuevo_sire = _copy(factura_ruc, ruc_contraparte=RUC_NO_HABIDO, key=nueva_ruc_key)
    sire[index_sire] = nuevo_sire

    # Contanet puede tener la version original o la nueva; se usa la misma nueva clave para no crear faltante extra.
    for index, factura in enumerate(contanet):
        if factura.key == factura_ruc.key:
            contanet[index] = _copy(factura, ruc_contraparte=RUC_NO_HABIDO, key=nueva_ruc_key)
            break

    discrepancias.append({"tipo": "ruc_no_habido", "clave": nueva_ruc_key})

    # 1 con RUC de dígito verificador inválido: misma factura en ambos orígenes.
    factura_invalida = sire[8]
    clave_invalida = "|".join(
        [RUC_DIGITO_INVALIDO, factura_invalida.tipo_cp, factura_invalida.serie, factura_invalida.numero]
    )
    sire[8] = _copy(factura_invalida, ruc_contraparte=RUC_DIGITO_INVALIDO, key=clave_invalida)
    for index, factura in enumerate(contanet):
        if factura.key == factura_invalida.key:
            contanet[index] = _copy(factura, ruc_contraparte=RUC_DIGITO_INVALIDO, key=clave_invalida)
            break

    discrepancias.append({"tipo": "ruc_invalido", "clave": clave_invalida})

    # RCE TXT con el mismo layout `rce_test_v0`.
    rce_path = output / "compras_rce.txt"
    rce_path.write_text("\n".join(_rce_line(factura) for factura in sire) + "\n", encoding="utf-8")

    # Excel Contanet con el mismo layout `contanet_test_v0`.
    contanet_path = output / "compras_contanet.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "CRUCE"
    sheet.append(CONTANET_HEADERS)
    for index, factura in enumerate(contanet, start=1):
        sheet.append(_contanet_row(factura, index))
    workbook.save(contanet_path)
    workbook.close()

    esperado = {
        "seed": seed,
        "anio_mes": ANIO_MES,
        "facturas_base": len(base_facturas),
        "total_discrepancias": len(discrepancias),
        "discrepancias": sorted(
            discrepancias,
            key=lambda item: (item["tipo"], item["clave"], item.get("origen", "")),
        ),
    }
    (output / "esperado.json").write_text(json.dumps(esperado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return esperado


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "muestras" / "cruce"))
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    esperado = gen_muestras_cruce(args.output_dir, seed=args.seed)
    print(json.dumps(esperado, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
