"""T3.3: validacion de RUC y reglas contra `padron_sunat`."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.engine.rules  # noqa: F401 - registra las reglas
from app.core.config import settings
from app.core.db import engine as app_engine
from app.engine.base import Comprobante, Contexto, PadronRow
from app.engine.registry import get
from app.engine.ruc import ruc_con_digito_verificador, ruc_valido
from app.engine.runner import run_cruces
from app.ingestion.padron import parse_padron_file
from scripts.cargar_padron import cargar_padron
from scripts.seed import seed

EMPRESA = UUID("00000000-0000-4000-8000-000000000001")
ANIO_MES = "202609"

RUC_VALIDO = "20131312955"
RUC_VALIDO_2 = "20100047218"
RUC_INVALIDO = "20100047219"

# RUC ficticios con checksum valido para el padron de prueba.
RUC_ACTIVO = ruc_con_digito_verificador("2099999998")
RUC_NO_HABIDO = ruc_con_digito_verificador("2099999997")
RUC_SSCO = ruc_con_digito_verificador("2099999996")
RUC_BAJA = ruc_con_digito_verificador("2099999995")
RUC_AUSENTE = ruc_con_digito_verificador("2099999994")

RUC_PADRON = [RUC_ACTIVO, RUC_NO_HABIDO, RUC_SSCO, RUC_BAJA]
CODIGOS_PADRON = {"RUC_NO_HABIDO", "RUC_SSCO", "RUC_NO_ACTIVO", "RUC_NO_EN_PADRON"}


def _comprobante(
    *,
    id_: int,
    origen: str,
    ruc: str,
    clave: str,
    fecha: date = date(2026, 9, 15),
) -> Comprobante:
    return Comprobante(
        id=id_,
        origen=origen,
        libro="C",
        tipo_cp="01",
        serie="F001",
        numero=str(id_),
        fecha_emision=fecha,
        ruc_contraparte=ruc,
        base_gravada=Decimal("100.00"),
        igv=Decimal("18.00"),
        total=Decimal("118.00"),
        clave_cruce=clave,
        linea_origen=id_,
    )


def _par(ruc: str, *, id_sire: int = 1, id_erp: int = 2) -> tuple[Comprobante, Comprobante]:
    clave = f"{ruc}|01|F001|1"
    return (
        _comprobante(id_=id_sire, origen="RCE", ruc=ruc, clave=clave),
        _comprobante(id_=id_erp, origen="ERP", ruc=ruc, clave=clave),
    )


def _contexto(
    *comprobantes: Comprobante, padron: dict[str, PadronRow] | None = None
) -> Contexto:
    return Contexto(
        empresa_id=EMPRESA,
        anio_mes=ANIO_MES,
        comprobantes=list(comprobantes),
        padron_cargado=bool(padron),
        padron=padron or {},
        tolerancia="0.01",
    )


def _padron(estado: str = "ACTIVO", *, no_habido: bool = False, ssco: bool = False) -> PadronRow:
    return PadronRow(
        ruc=RUC_ACTIVO,
        razon_social="PROVEEDOR DE PRUEBA S.A.C.",
        estado=estado,
        condicion="HABIDO",
        no_habido=no_habido,
        ssco=ssco,
    )


def test_ruc_invalido_acepta_validos_y_marca_digito_y_longitud() -> None:
    regla = get("RUC_INVALIDO", 1)

    assert regla.evaluar(
        _contexto(
            _comprobante(
                id_=1,
                origen="RCE",
                ruc=RUC_VALIDO,
                clave=f"{RUC_VALIDO}|01|F001|1",
            ),
            _comprobante(
                id_=2,
                origen="ERP",
                ruc=RUC_VALIDO_2,
                clave=f"{RUC_VALIDO_2}|01|F001|2",
            ),
        )
    ) == []
    assert ruc_valido(RUC_VALIDO) and ruc_valido(RUC_VALIDO_2)

    alertas = regla.evaluar(
        _contexto(
            *_par(RUC_INVALIDO, id_sire=3, id_erp=4),
            _comprobante(
                id_=5,
                origen="RCE",
                ruc="2010004721",
                clave="2010004721|01|F001|5",
            ),
        )
    )
    por_clave = {alerta.clave: alerta for alerta in alertas}

    assert set(por_clave) == {RUC_INVALIDO, "2010004721"}

    digito = por_clave[RUC_INVALIDO]
    assert digito.severidad == "roja"
    assert digito.detalle["esperado"] == {
        "longitud": 11,
        "digito_verificador": "8",
        "ruc_valido": True,
    }
    assert digito.detalle["encontrado"] == {
        "longitud": 11,
        "digito_verificador": "9",
        "ruc_valido": False,
    }
    assert digito.detalle["comprobante_sire_id"] == 3
    assert digito.detalle["comprobante_erp_id"] == 4
    assert digito.detalle["comprobante_ids"] == [3, 4]

    corto = por_clave["2010004721"]
    assert corto.severidad == "roja"
    assert corto.detalle["esperado"]["digito_verificador"] is None
    assert corto.detalle["encontrado"] == {
        "longitud": 10,
        "digito_verificador": None,
        "ruc_valido": False,
    }
    assert corto.detalle["comprobante_sire_id"] == 5
    assert corto.detalle["comprobante_erp_id"] is None


def test_ruc_no_habido() -> None:
    padron = {
        RUC_NO_HABIDO: PadronRow(
            ruc=RUC_NO_HABIDO,
            razon_social="PROVEEDOR NO HABIDO S.A.C.",
            estado="ACTIVO",
            condicion="HABIDO",
            no_habido=True,
            ssco=False,
        )
    }
    alertas = get("RUC_NO_HABIDO", 1).evaluar(
        _contexto(*_par(RUC_NO_HABIDO, id_sire=1, id_erp=2), padron=padron)
    )

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.clave == RUC_NO_HABIDO
    assert alerta.severidad == "roja"
    assert alerta.detalle["esperado"] == {"no_habido": False}
    assert alerta.detalle["encontrado"]["no_habido"] is True
    assert alerta.detalle["encontrado"]["ruc"] == RUC_NO_HABIDO
    assert alerta.detalle["comprobante_sire_id"] == 1
    assert alerta.detalle["comprobante_erp_id"] == 2

    # Un RUC valido pero ausente del padron no dispara esta regla.
    assert get("RUC_NO_HABIDO", 1).evaluar(
        _contexto(*_par(RUC_AUSENTE), padron=padron)
    ) == []


def test_ruc_ssco() -> None:
    padron = {
        RUC_SSCO: PadronRow(
            ruc=RUC_SSCO,
            razon_social="PROVEEDOR CON SSCO S.A.C.",
            estado="ACTIVO",
            condicion="HABIDO",
            no_habido=False,
            ssco=True,
        )
    }
    alertas = get("RUC_SSCO", 1).evaluar(
        _contexto(*_par(RUC_SSCO, id_sire=3, id_erp=4), padron=padron)
    )

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.clave == RUC_SSCO
    assert alerta.severidad == "roja"
    assert alerta.detalle["esperado"] == {"ssco": False}
    assert alerta.detalle["encontrado"]["ssco"] is True
    assert alerta.detalle["comprobante_sire_id"] == 3
    assert alerta.detalle["comprobante_erp_id"] == 4


def test_ruc_no_activo() -> None:
    padron = {
        RUC_BAJA: PadronRow(
            ruc=RUC_BAJA,
            razon_social="PROVEEDOR DADO DE BAJA S.A.C.",
            estado="BAJA",
            condicion="HABIDO",
            no_habido=False,
            ssco=False,
        )
    }
    alertas = get("RUC_NO_ACTIVO", 1).evaluar(
        _contexto(*_par(RUC_BAJA, id_sire=5, id_erp=6), padron=padron)
    )

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.clave == RUC_BAJA
    assert alerta.severidad == "ambar"
    assert alerta.detalle["esperado"] == {"estado": "ACTIVO"}
    assert alerta.detalle["encontrado"]["estado"] == "BAJA"
    assert alerta.detalle["comprobante_sire_id"] == 5
    assert alerta.detalle["comprobante_erp_id"] == 6

    # ACTIVO no genera alerta.
    assert get("RUC_NO_ACTIVO", 1).evaluar(
        _contexto(*_par(RUC_ACTIVO), padron={RUC_ACTIVO: _padron()})
    ) == []


def test_ruc_no_en_padron_solo_para_ruc_valido() -> None:
    regla = get("RUC_NO_EN_PADRON", 1)
    alertas = regla.evaluar(
        _contexto(*_par(RUC_AUSENTE, id_sire=7, id_erp=8), padron={RUC_ACTIVO: _padron()})
    )

    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta.clave == RUC_AUSENTE
    assert alerta.severidad == "ambar"
    assert alerta.detalle["esperado"] == {"en_padron": True}
    assert alerta.detalle["encontrado"] == {"en_padron": False}
    assert alerta.detalle["comprobante_sire_id"] == 7
    assert alerta.detalle["comprobante_erp_id"] == 8

    # Un RUC invalido se reporta con RUC_INVALIDO, no como ausente del padron.
    assert regla.evaluar(
        _contexto(
            *_par(RUC_INVALIDO),
            _comprobante(
                id_=9,
                origen="RCE",
                ruc=RUC_VALIDO,
                clave=f"{RUC_VALIDO}|01|F001|9",
            ),
            padron={RUC_VALIDO: _padron()},
        )
    ) == []


def test_parser_padron_test_v0_separado_por_pipe(tmp_path: Path) -> None:
    archivo = tmp_path / "padron.txt"
    archivo.write_text(
        "\n".join(
            [
                f"{RUC_ACTIVO}|PROVEEDOR ACTIVO S.A.C.|ACTIVO|HABIDO|0|0",
                "123|RUC CORTO|ACTIVO|HABIDO|0|0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    resultado = parse_padron_file(archivo)

    assert [fila.ruc for fila in resultado.filas] == [RUC_ACTIVO]
    assert resultado.filas[0].estado == "ACTIVO"
    assert resultado.filas[0].no_habido is False
    assert len(resultado.errores) == 1
    assert resultado.errores[0].linea == 2


async def _insertar_datos(owner, carga_id: UUID) -> None:
    pares = [
        (RUC_ACTIVO, 1),
        (RUC_NO_HABIDO, 2),
        (RUC_SSCO, 3),
        (RUC_BAJA, 4),
        (RUC_AUSENTE, 5),
        (RUC_INVALIDO, 6),
    ]
    async with owner.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO carga (id, empresa_id, anio_mes, tipo, storage_key, sha256, estado, creado_en)
                VALUES (:id, :empresa_id, :anio_mes, 'RCE_TXT', 'padron', :sha256, 'procesada', :creado)
                """
            ),
            {
                "id": carga_id,
                "empresa_id": EMPRESA,
                "anio_mes": ANIO_MES,
                "sha256": "a" * 64,
                "creado": datetime(2026, 10, 1, tzinfo=timezone.utc),
            },
        )
        for ruc, numero in pares:
            clave = f"{ruc}|01|F001|{numero}"
            for origen, linea in (("RCE", numero * 10), ("ERP", numero * 10 + 1)):
                await conn.execute(
                    text(
                        """
                        INSERT INTO comprobante (
                            empresa_id, anio_mes, origen, libro, tipo_cp, serie, numero,
                            fecha_emision, ruc_contraparte, base_gravada, igv, total,
                            carga_id, linea_origen, clave_cruce
                        )
                        VALUES (
                            :empresa_id, :anio_mes, :origen, 'C', '01', 'F001', :numero,
                            '2026-09-15', :ruc, 100.00, 18.00, 118.00,
                            :carga_id, :linea, :clave
                        )
                        """
                    ),
                    {
                        "empresa_id": EMPRESA,
                        "anio_mes": ANIO_MES,
                        "origen": origen,
                        "numero": str(numero),
                        "ruc": ruc,
                        "carga_id": carga_id,
                        "linea": linea,
                        "clave": clave,
                    },
                )


async def _limpiar(owner) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                """
                DELETE FROM bitacora
                WHERE accion='cruce_run'
                  AND entidad_id IN (
                      SELECT id::text FROM cruce_run
                      WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes
                  )
                """
            ),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text("DELETE FROM alerta WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes"),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text("DELETE FROM cruce_run WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes"),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text(
                """
                DELETE FROM comprobante
                WHERE carga_id IN (
                    SELECT id FROM carga
                    WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes
                )
                """
            ),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )
        await conn.execute(
            text("DELETE FROM carga WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes"),
            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
        )


def _padron_line(ruc: str, razon: str, estado: str, no_habido: int, ssco: int) -> str:
    return f"{ruc}|{razon}|{estado}|HABIDO|{no_habido}|{ssco}"


def test_padron_vacio_omite_reglas_y_cargado_las_ejecuta(tmp_path: Path) -> None:
    """Aceptacion T3.3: omision no silenciosa y cada regla de padron dispara."""

    async def run() -> None:
        await seed()
        owner = create_async_engine(settings.database_url_owner)
        factory = async_sessionmaker(owner, expire_on_commit=False)
        carga_id = uuid4()
        try:
            await _limpiar(owner)
            await _insertar_datos(owner, carga_id)

            # 1) padron global vacio: se ejecuta en una transaccion que se revierte
            #    para no borrar un padron real; se verifica la fila de cruce_run.
            session = factory()
            await session.begin()
            try:
                await session.execute(text("DELETE FROM padron_sunat"))
                vacio = await run_cruces(EMPRESA, ANIO_MES, session=session)
                persistido = (
                    await session.execute(
                        text("SELECT resumen FROM cruce_run WHERE id=:id"),
                        {"id": vacio["id"]},
                    )
                ).scalar_one()
                alertas_vacio = {
                    (fila[0], fila[1])
                    for fila in (
                        await session.execute(
                            text(
                                """
                                SELECT regla_codigo, clave
                                FROM alerta
                                WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes
                                """
                            ),
                            {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
                        )
                    ).all()
                }
            finally:
                await session.rollback()
                await session.close()

            assert vacio["resumen"]["padron_cargado"] is False
            assert persistido["padron_cargado"] is False
            omitidas = {item["codigo"] for item in vacio["resumen"]["reglas_omitidas"]}
            assert omitidas == CODIGOS_PADRON
            assert all(
                item["motivo"] == "padron_sunat vacia"
                for item in vacio["resumen"]["reglas_omitidas"]
            )
            assert (
                vacio["resumen"]["reglas_ejecutadas"] + len(omitidas)
                == vacio["resumen"]["reglas"]
            )
            # Las reglas que no dependen del padron siguen ejecutandose.
            assert alertas_vacio == {("RUC_INVALIDO", RUC_INVALIDO)}

            # 2) cargar el padron de prueba con el script (upsert).
            archivo = tmp_path / "padron_test.txt"
            archivo.write_text(
                "\n".join(
                    [
                        _padron_line(RUC_ACTIVO, "PROVEEDOR ACTIVO S.A.C.", "ACTIVO", 0, 0),
                        _padron_line(
                            RUC_NO_HABIDO, "PROVEEDOR NO HABIDO S.A.C.", "ACTIVO", 1, 0
                        ),
                        _padron_line(RUC_SSCO, "PROVEEDOR CON SSCO S.A.C.", "ACTIVO", 0, 1),
                        _padron_line(RUC_BAJA, "PROVEEDOR DADO DE BAJA S.A.C.", "BAJA", 0, 0),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            carga = await cargar_padron(archivo, actualizado_en=date(2026, 9, 30))
            assert carga["filas_cargadas"] == 4
            assert carga["errores"] == []

            # 3) con padron cargado no se omite ninguna regla.
            await app_engine.dispose()
            lleno = await run_cruces(EMPRESA, ANIO_MES)
            assert lleno["resumen"]["padron_cargado"] is True
            assert lleno["resumen"]["reglas_omitidas"] == []

            async with owner.connect() as conn:
                filas = (
                    await conn.execute(
                        text(
                            """
                            SELECT regla_codigo, clave, severidad, detalle
                            FROM alerta
                            WHERE empresa_id=:empresa_id AND anio_mes=:anio_mes
                            """
                        ),
                        {"empresa_id": EMPRESA, "anio_mes": ANIO_MES},
                    )
                ).mappings().all()

            actuales = {(fila["regla_codigo"], fila["clave"]) for fila in filas}
            assert actuales == {
                ("RUC_INVALIDO", RUC_INVALIDO),
                ("RUC_NO_HABIDO", RUC_NO_HABIDO),
                ("RUC_SSCO", RUC_SSCO),
                ("RUC_NO_ACTIVO", RUC_BAJA),
                ("RUC_NO_EN_PADRON", RUC_AUSENTE),
            }

            por_codigo = {fila["regla_codigo"]: fila for fila in filas}
            assert por_codigo["RUC_NO_HABIDO"]["severidad"] == "roja"
            assert por_codigo["RUC_SSCO"]["severidad"] == "roja"
            assert por_codigo["RUC_NO_ACTIVO"]["severidad"] == "ambar"
            assert por_codigo["RUC_NO_EN_PADRON"]["severidad"] == "ambar"

            detalle = por_codigo["RUC_NO_HABIDO"]["detalle"]
            assert detalle["esperado"] == {"no_habido": False}
            assert detalle["encontrado"]["no_habido"] is True
            assert detalle["comprobante_sire_id"] is not None
            assert detalle["comprobante_erp_id"] is not None
            assert detalle["comprobante_sire_id"] != detalle["comprobante_erp_id"]

            # Un RUC limpio y ACTIVO no genera alerta.
            assert ("RUC_INVALIDO", RUC_ACTIVO) not in actuales
            assert ("RUC_NO_ACTIVO", RUC_ACTIVO) not in actuales
        finally:
            await _limpiar(owner)
            async with owner.begin() as conn:
                await conn.execute(
                    text("DELETE FROM padron_sunat WHERE ruc = ANY(:rucs)"),
                    {"rucs": RUC_PADRON},
                )
            await owner.dispose()
            await app_engine.dispose()

    asyncio.run(run())
