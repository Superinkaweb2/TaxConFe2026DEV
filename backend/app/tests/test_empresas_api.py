"""T3.9: detalle de empresa con RLS y roles por empresa."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import httpx

from app.core.db import engine as app_engine
from app.main import app
from scripts.seed import SEED_PASSWORD_DEFAULT, seed

EMPRESA_A = UUID("00000000-0000-4000-8000-000000000001")
EMPRESA_B = UUID("00000000-0000-4000-8000-000000000002")


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(
        "/auth/login",
        json={"email": email, "password": SEED_PASSWORD_DEFAULT},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def test_detalle_empresa_respeta_rls_y_roles() -> None:
    async def run() -> None:
        await seed()
        transport = httpx.ASGITransport(app=app)
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                revisor = await _login(client, "revisor@example.test")
                cliente = await _login(client, "cliente@example.test")

                detalle = await client.get(
                    f"/empresas/{EMPRESA_A}", headers=_headers(revisor)
                )
                assert detalle.status_code == 200, detalle.text
                body = detalle.json()
                assert body["id"] == str(EMPRESA_A)
                assert body["ruc"] == "20000000001"
                assert body["razon_social"] == "Empresa de Prueba 01"
                assert body["activo"] is True
                assert body["roles"] == ["revisor"]

                cliente_detalle = await client.get(
                    f"/empresas/{EMPRESA_A}", headers=_headers(cliente)
                )
                assert cliente_detalle.status_code == 200, cliente_detalle.text
                assert cliente_detalle.json()["roles"] == ["cliente"]

                # La empresa existe, pero RLS no se la muestra a este usuario.
                otra = await client.get(
                    f"/empresas/{EMPRESA_B}", headers=_headers(revisor)
                )
                assert otra.status_code == 404, otra.text
                assert otra.json()["detail"] == "Empresa no encontrada"

                inexistente = await client.get(
                    f"/empresas/{uuid4()}", headers=_headers(cliente)
                )
                assert inexistente.status_code == 404

                sin_token = await client.get(f"/empresas/{EMPRESA_A}")
                assert sin_token.status_code == 401
        finally:
            await app_engine.dispose()

    asyncio.run(run())
