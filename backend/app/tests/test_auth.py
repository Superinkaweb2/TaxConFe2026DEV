"""Tests obligatorios T1.8: JWT, RLS por empresa, RBAC y sin token."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.db import engine as app_engine
from app.main import app
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = "00000000-0000-4000-8000-000000000001"
EMPRESA_B = "00000000-0000-4000-8000-000000000002"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(
        "/auth/login",
        json={"email": email, "password": SEED_PASSWORD_DEFAULT},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    return body["access_token"]


async def _crear_alerta(empresa_id: str) -> int:
    owner_engine = create_async_engine(settings.database_url_owner)
    try:
        async with owner_engine.begin() as conn:
            result = await conn.execute(
                text(
                    """
                    INSERT INTO alerta (
                        empresa_id, anio_mes, regla_codigo, regla_version,
                        severidad, estado, detalle, clave
                    )
                    VALUES (
                        :empresa_id, '202611', 'TEST_APROBACION', 1,
                        'ambar', 'abierta', '{"origen":"test"}', 'test'
                    )
                    RETURNING id
                    """
                ),
                {"empresa_id": empresa_id},
            )
            return int(result.scalar_one())
    finally:
        await owner_engine.dispose()


async def _limpiar_alerta(alerta_id: int) -> None:
    owner_engine = create_async_engine(settings.database_url_owner)
    try:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM bitacora WHERE entidad = 'alerta' AND entidad_id = :id"),
                {"id": str(alerta_id)},
            )
            await conn.execute(text("DELETE FROM alerta WHERE id = :id"), {"id": alerta_id})
    finally:
        await owner_engine.dispose()


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_cliente_empresa_a_no_ve_empresa_b() -> None:
    async def run() -> None:
        await seed()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            token = await _login(client, "cliente@example.test")
            response = await client.get("/empresas", headers=_headers(token))

        assert response.status_code == 200
        empresas = response.json()
        ids = {e["id"] for e in empresas}
        rucs = {e["ruc"] for e in empresas}
        assert EMPRESA_A in ids
        assert EMPRESA_B not in ids
        assert len(empresas) == 1
        assert "20000000002" not in rucs
        assert empresas[0]["roles"] == ["cliente"]

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())


def test_admin_ff_ve_todas_las_empresas() -> None:
    async def run() -> None:
        await seed()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            token = await _login(client, "admin@example.test")
            response = await client.get("/empresas", headers=_headers(token))

        assert response.status_code == 200
        empresas = response.json()
        assert len(empresas) == 9
        assert {e["id"] for e in empresas} >= {EMPRESA_A, EMPRESA_B}
        assert all("admin" in e["roles"] for e in empresas)

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())


def test_especialista_no_puede_aprobar() -> None:
    async def run() -> None:
        await seed()
        alerta_id = await _crear_alerta(EMPRESA_A)
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                token = await _login(client, "especialista@example.test")
                response = await client.post(
                    f"/alertas/{alerta_id}/aprobar", headers=_headers(token)
                )
            assert response.status_code == 403
        finally:
            await _limpiar_alerta(alerta_id)

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())


def test_revisor_puede_aprobar() -> None:
    async def run() -> None:
        await seed()
        alerta_id = await _crear_alerta(EMPRESA_A)
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                token = await _login(client, "revisor@example.test")
                response = await client.post(
                    f"/alertas/{alerta_id}/aprobar", headers=_headers(token)
                )
            assert response.status_code == 200, response.text
            assert response.json()["ok"] is True
        finally:
            await _limpiar_alerta(alerta_id)

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())


def test_sin_token_devuelve_401() -> None:
    async def run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/empresas")
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"

    try:
        _run(run())
    finally:
        _run(app_engine.dispose())
