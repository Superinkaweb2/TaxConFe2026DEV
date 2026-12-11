"""Superadmin: permisos mínimos, protección contra lockout y auditoría."""

from __future__ import annotations

from uuid import UUID

import httpx
import pytest
from sqlalchemy import text

from app.core.db import async_session
from app.core.db import engine as app_engine
from app.core.rbac import CurrentUser, Membership
from app.core.security import create_access_token
from app.main import app
from scripts.seed import seed

SUPERADMIN_EMAIL = "superadmin@example.test"


def _token(usuario_id: str, email: str, admin_ff: bool = False) -> str:
    return create_access_token(
        subject=usuario_id,
        email=email,
        es_admin_ff=admin_ff,
        mfa_activo=False,
    )


async def _id_por_email(email: str) -> str:
    async with async_session() as session:
        async with session.begin():
            resultado = await session.execute(
                text("SELECT id::text FROM usuario WHERE email = :email"),
                {"email": email},
            )
            return str(resultado.scalar_one())


async def _insertar_superadmin() -> str:
    async with async_session() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    INSERT INTO usuario (
                        email, nombre, password_hash, activo,
                        es_admin_ff, es_superadmin
                    ) VALUES (
                        :email, 'Superadmin de prueba', NULL, true, true, true
                    )
                    ON CONFLICT (email) DO UPDATE SET
                        activo = true,
                        es_admin_ff = true,
                        es_superadmin = true
                    """
                ),
                {"email": SUPERADMIN_EMAIL},
            )
    return await _id_por_email(SUPERADMIN_EMAIL)


async def _limpiar_superadmin(usuario_id: str) -> None:
    async with async_session() as session:
        async with session.begin():
            await session.execute(
                text("DELETE FROM usuario WHERE id = :id"), {"id": usuario_id}
            )


@pytest.mark.asyncio
async def test_superadmin_incluye_todo_admin_y_gestiona_admins() -> None:
    await seed()
    superadmin_id = await _insertar_superadmin()
    revisor_id = await _id_por_email("revisor@example.test")
    revisor_id_antes = revisor_id

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            auth = {"Authorization": f"Bearer {_token(superadmin_id, SUPERADMIN_EMAIL)}"}
            lista = await client.get("/superadmin/usuarios", headers=auth)
            assert lista.status_code == 200, lista.text
            emails = {item["email"] for item in lista.json()}
            assert SUPERADMIN_EMAIL in emails
            assert "revisor@example.test" in emails

            cambio = await client.patch(
                f"/superadmin/usuarios/{revisor_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={"es_admin_ff": True, "es_superadmin": True},
            )
            assert cambio.status_code == 200, cambio.text
            body = cambio.json()
            assert body["es_admin_ff"] is True
            assert body["es_superadmin"] is True
            assert body["activo"] is True
            assert body["id"] == revisor_id_antes

            # Restaura el usuario semilla para no contaminar otros tests.
            restaurar = await client.patch(
                f"/superadmin/usuarios/{revisor_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={"es_admin_ff": False, "es_superadmin": False},
            )
            assert restaurar.status_code == 200
    finally:
        await _limpiar_superadmin(superadmin_id)
        await app_engine.dispose()

    usuario = CurrentUser(
        id=UUID(superadmin_id),
        email=SUPERADMIN_EMAIL,
        nombre="Superadmin",
        es_admin_ff=False,
        es_superadmin=True,
        mfa_activo=False,
        empresa_ids=[],
        memberships=[Membership(empresa_id=UUID(revisor_id), rol="cliente")],
    )
    assert usuario.has_role("admin", "especialista", "revisor")
    assert usuario.can_manage_admins()
    assert "admin" in usuario.roles_for(UUID(revisor_id))
    assert "superadmin" in usuario.roles_for(UUID(revisor_id))


@pytest.mark.asyncio
async def test_no_superadmin_no_gestiona_ni_se_promueve() -> None:
    await seed()
    revisor_id = await _id_por_email("revisor@example.test")
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            auth = {"Authorization": f"Bearer {_token(revisor_id, 'revisor@example.test')}"}
            assert (await client.get("/superadmin/usuarios", headers=auth)).status_code == 403
            intento = await client.patch(
                f"/superadmin/usuarios/{revisor_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={"es_superadmin": True},
            )
            assert intento.status_code == 403
    finally:
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_no_revocar_ultimo_superadmin_activo() -> None:
    await seed()
    superadmin_id = await _insertar_superadmin()

    async with async_session() as session:
        async with session.begin():
            otros = await session.execute(
                text(
                    """
                    SELECT count(*) FROM usuario
                    WHERE id <> :id AND es_superadmin = true AND activo = true
                    """
                ),
                {"id": superadmin_id},
            )
            hay_otros = int(otros.scalar_one()) > 0
    if hay_otros:
        await _limpiar_superadmin(superadmin_id)
        pytest.skip("Ya hay otro superadmin activo en la base de pruebas.")

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            auth = {"Authorization": f"Bearer {_token(superadmin_id, SUPERADMIN_EMAIL)}"}
            respuesta = await client.patch(
                f"/superadmin/usuarios/{superadmin_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={"es_superadmin": False},
            )
            assert respuesta.status_code == 409
    finally:
        await _limpiar_superadmin(superadmin_id)
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_cambios_de_admin_quedan_en_bitacora() -> None:
    await seed()
    superadmin_id = await _insertar_superadmin()
    revisor_id = await _id_por_email("revisor@example.test")

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            auth = {"Authorization": f"Bearer {_token(superadmin_id, SUPERADMIN_EMAIL)}"}
            respuesta = await client.patch(
                f"/superadmin/usuarios/{revisor_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={"es_admin_ff": True},
            )
            assert respuesta.status_code == 200, respuesta.text

            async with async_session() as session:
                async with session.begin():
                    await session.execute(
                        text(
                            "SET LOCAL app.empresa_ids = "
                            "'00000000-0000-4000-8000-000000000001'"
                        )
                    )
                    cantidad = await session.execute(
                        text(
                            """
                            SELECT count(*) FROM bitacora
                            WHERE accion = 'superadmin_usuario'
                              AND entidad = 'usuario'
                              AND entidad_id = :id
                              AND usuario_id = :actor
                            """
                        ),
                        {"id": revisor_id, "actor": superadmin_id},
                    )
                    assert int(cantidad.scalar_one()) >= 1

            # Restaura permiso original; el log append-only permanece.
            restaurar = await client.patch(
                f"/superadmin/usuarios/{revisor_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={"es_admin_ff": False},
            )
            assert restaurar.status_code == 200
    finally:
        await _limpiar_superadmin(superadmin_id)
        await app_engine.dispose()
