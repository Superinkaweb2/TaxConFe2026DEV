"""T3.2: reglas puras de cruce de compras."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import app.engine.rules  # noqa: F401 - registra las reglas
from app.engine.base import Comprobante, Contexto
from app.engine.registry import get


def _comprobante(
    *,
    id_: int,
    origen: str,
    clave: str,
    base: str = "100.00",
    igv: str = "18.00",
    total: str = "118.00",
    fecha: date = date(2026, 11, 10),
    linea: int | None = None,
    extra: dict | None = None,
) -> Comprobante:
    return Comprobante(
        id=id_,
        origen=origen,
        libro="C",
        tipo_cp="01",
        serie="F001",
        numero=str(id_),
        fecha_emision=fecha,
        ruc_contraparte=clave.split("|")[0],
        base_gravada=Decimal(base),
        igv=Decimal(igv),
        total=Decimal(total),
        clave_cruce=clave,
        linea_origen=linea if linea is not None else id_,
        extra=extra or {},
    )


def _contexto(*comprobantes: Comprobante) -> Contexto:
    return Contexto(
        empresa_id="00000000-0000-4000-8000-000000000001",
        anio_mes="202611",
        comprobantes=list(comprobantes),
        tolerancia="0.01",
    )


def test_cruce_sire_sin_erp() -> None:
    contexto = _contexto(
        _comprobante(id_=1, origen="RCE", clave="20131312955|01|F001|1"),
        _comprobante(id_=2, origen="ERP", clave="20100047218|01|F001|2"),
    )
    alertas = get("CRUCE_SIRE_SIN_ERP", 1).evaluar(contexto)

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.clave == "20131312955|01|F001|1"
    assert alerta.severidad == "ambar"
    assert alerta.detalle["esperado"] == {"en_erp": True}
    assert alerta.detalle["encontrado"] == {"en_erp": False, "en_sire": True}
    assert alerta.detalle["comprobante_sire_id"] == 1
    assert alerta.detalle["comprobante_erp_id"] is None


def test_cruce_erp_sin_sire() -> None:
    contexto = _contexto(
        _comprobante(id_=1, origen="RCE", clave="20131312955|01|F001|1"),
        _comprobante(id_=2, origen="ERP", clave="20100047218|01|F001|2"),
    )
    alertas = get("CRUCE_ERP_SIN_SIRE", 1).evaluar(contexto)

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.clave == "20100047218|01|F001|2"
    assert alerta.severidad == "ambar"
    assert alerta.detalle["esperado"] == {"en_sire": True}
    assert alerta.detalle["encontrado"] == {"en_sire": False, "en_erp": True}
    assert alerta.detalle["comprobante_sire_id"] is None
    assert alerta.detalle["comprobante_erp_id"] == 2


def test_cruce_importe_diferente_solo_sobre_tolerancia() -> None:
    clave = "20500000001|01|F001|1"
    contexto = _contexto(
        _comprobante(id_=1, origen="RCE", clave=clave, base="100.00", igv="18.00", total="118.00"),
        _comprobante(id_=2, origen="ERP", clave=clave, base="100.01", igv="18.00", total="118.01"),
    )
    assert get("CRUCE_IMPORTE_DIFERENTE", 1).evaluar(contexto) == []

    contexto = _contexto(
        _comprobante(id_=1, origen="RCE", clave=clave, base="100.00", igv="18.00", total="118.00"),
        _comprobante(id_=2, origen="ERP", clave=clave, base="110.00", igv="19.80", total="129.80"),
    )
    alertas = get("CRUCE_IMPORTE_DIFERENTE", 1).evaluar(contexto)

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.severidad == "roja"
    assert alerta.detalle["esperado"]["base_gravada"] == "100.00"
    assert alerta.detalle["encontrado"]["base_gravada"] == "110.00"
    assert alerta.detalle["campos_diferentes"] == ["base_gravada", "igv", "total"]
    assert alerta.detalle["comprobante_sire_id"] == 1
    assert alerta.detalle["comprobante_erp_id"] == 2


def test_comp_duplicado_por_origen() -> None:
    clave = "20500000001|01|F001|1"
    contexto = _contexto(
        _comprobante(id_=1, origen="RCE", clave=clave, linea=1),
        _comprobante(id_=2, origen="RCE", clave=clave, linea=2),
        _comprobante(id_=3, origen="ERP", clave=clave, linea=1),
    )
    alertas = get("COMP_DUPLICADO", 1).evaluar(contexto)

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.clave == f"RCE|{clave}"
    assert alerta.severidad == "roja"
    assert alerta.detalle["origen"] == "RCE"
    assert alerta.detalle["esperado"] == {"repeticiones": 1}
    assert alerta.detalle["encontrado"]["repeticiones"] == 2
    assert alerta.detalle["comprobante_ids"] == [1, 2]
    assert alerta.detalle["comprobante_sire_id"] == 1
    assert alerta.detalle["comprobante_erp_id"] is None


def test_igv_inconsistente_desde_extra() -> None:
    contexto = _contexto(
        _comprobante(
            id_=1,
            origen="RCE",
            clave="20131312955|01|F001|1",
            extra={"invariantes_fallidas": ["IGV_INCONSISTENTE"]},
        ),
        _comprobante(
            id_=2,
            origen="RCE",
            clave="20100047218|01|F001|2",
            extra={"invariantes_fallidas": ["TOTAL_INCONSISTENTE"]},
        ),
    )
    alertas = get("IGV_INCONSISTENTE", 1).evaluar(contexto)

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.severidad == "ambar"
    assert alerta.clave.endswith("20131312955|01|F001|1|1")
    assert alerta.detalle["esperado"] == {"invariantes_fallidas": [], "cumple": True}
    assert alerta.detalle["encontrado"]["invariantes_fallidas"] == ["IGV_INCONSISTENTE"]
    assert alerta.detalle["encontrado"]["cumple"] is False


def test_total_inconsistente_desde_extra() -> None:
    contexto = _contexto(
        _comprobante(
            id_=1,
            origen="ERP",
            clave="20131312955|01|F001|1",
            extra={"invariantes_fallidas": ["IGV_INCONSISTENTE", "TOTAL_INCONSISTENTE"], "otros": "0.00"},
        )
    )
    alertas = get("TOTAL_INCONSISTENTE", 1).evaluar(contexto)

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.severidad == "ambar"
    assert alerta.detalle["encontrado"]["invariantes_fallidas"] == [
        "IGV_INCONSISTENTE",
        "TOTAL_INCONSISTENTE",
    ]
    assert alerta.detalle["encontrado"]["otros"] == "0.00"


def test_fecha_futura_solo_posterior_al_periodo() -> None:
    regla = get("FECHA_FUTURA", 1)

    alertas = regla.evaluar(
        _contexto(
            _comprobante(
                id_=1,
                origen="RCE",
                clave="20131312955|01|F001|1",
                fecha=date(2026, 12, 1),
            ),
            _comprobante(
                id_=2,
                origen="RCE",
                clave="20100047218|01|F001|2",
                fecha=date(2026, 10, 31),
            ),
            _comprobante(
                id_=3,
                origen="ERP",
                clave="20500000001|01|F001|3",
                fecha=date(2026, 11, 30),
            ),
        )
    )

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.clave.endswith("20131312955|01|F001|1|1")
    assert alerta.severidad == "ambar"
    assert alerta.detalle["esperado"] == {"fecha_emision_maxima": "2026-11-30"}
    assert alerta.detalle["encontrado"] == {"fecha_emision": "2026-12-01"}
