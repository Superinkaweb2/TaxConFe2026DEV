"""CRUD de usuarios: superadmin global y admins por empresa."""

from __future__ import annotations

import random
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.db import async_session
from app.core.db import engine as app_engine
from app.core.security import create_access_token
from app.main import app
from scripts.seed import seed

EMPRESA_A = UUID("00000000-0000-4000-8000-000000000001")
EMPRESA_B = UUID("00000000-0000-4000-8000-000000000002")


def _token(usuario_id: UUID | str, email: str) -> str:
    return create_access_token(
        subject=str(usuario_id),
        email=email,
        es_admin_ff=False,
        mfa_activo=False,
    )


async def _id_por_email(email: str) -> UUID:
    async with async_session() as session:
        async with session.begin():
            resultado = await session.execute(
                text("SELECT id::text FROM usuario WHERE email = :email"),
                {"email": email},
            )
            return UUID(str(resultado.scalar_one()))


async def _crear_superadmin(email: str) -> UUID:
    async with async_session() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    INSERT INTO usuario (
                        email, nombre, password_hash, activo,
                        es_admin_ff, es_superadmin
                    ) VALUES (
                        :email, 'Superadmin de gestión', NULL, true, true, true
                    )
                    ON CONFLICT (email) DO UPDATE SET
                        activo = true,
                        es_admin_ff = true,
                        es_superadmin = true
                    """
                ),
                {"email": email},
            )
    return await _id_por_email(email)


async def _limpiar(emails: list[str], empresas: list[UUID]) -> None:
    owner = create_async_engine(settings.database_url_owner)
    try:
        async with owner.begin() as conn:
            for email in emails:
                usuario_id = await conn.scalar(
                    text("SELECT id FROM usuario WHERE email = :email"),
                    {"email": email},
                )
                if usuario_id is None:
                    continue
                await conn.execute(
                    text("DELETE FROM membresia WHERE usuario_id = :usuario_id"),
                    {"usuario_id": usuario_id},
                )
                await conn.execute(
                    text("DELETE FROM usuario WHERE id = :usuario_id"),
                    {"usuario_id": usuario_id},
                )
            for empresa_id in empresas:
                await conn.execute(
                    text("DELETE FROM membresia WHERE empresa_id = :empresa_id"),
                    {"empresa_id": empresa_id},
                )
                await conn.execute(
                    text("DELETE FROM empresa WHERE id = :empresa_id"),
                    {"empresa_id": empresa_id},
                )
    finally:
        await owner.dispose()


async def _auditorias(accion: str, entidad_id: str) -> int:
    owner = create_async_engine(settings.database_url_owner)
    try:
        async with owner.connect() as conn:
            cantidad = await conn.scalar(
                text(
                    """
                    SELECT count(*) FROM bitacora
                    WHERE accion = :accion AND entidad_id = :entidad_id
                    """
                ),
                {"accion": accion, "entidad_id": entidad_id},
            )
            return int(cantidad or 0)
    finally:
        await owner.dispose()


def _ruc_unico() -> str:
    aleatorio = random.SystemRandom()
    return "20" + "".join(str(aleatorio.randint(0, 9)) for _ in range(9))


@pytest.mark.asyncio
async def test_superadmin_crea_cliente_admin_con_membresia_y_auditoria() -> None:
    await seed()
    sufijo = uuid4().hex
    superadmin_email = f"superadmin-gestion-{sufijo}@example.test"
    cliente_email = f"cliente-admin-{sufijo}@example.test"
    superadmin_id = await _crear_superadmin(superadmin_email)

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            auth = {"Authorization": f"Bearer {_token(superadmin_id, superadmin_email)}"}
            respuesta = await client.post(
                "/superadmin/usuarios",
                headers={**auth, "Content-Type": "application/json"},
                json={
                    "email": cliente_email,
                    "nombre": "Cliente Administrador",
                    "membresias": [
                        {"empresa_id": str(EMPRESA_A), "rol": "admin"}
                    ],
                },
            )
            assert respuesta.status_code == 201, respuesta.text
            body = respuesta.json()
            assert body["email"] == cliente_email
            assert body["activo"] is True
            assert body["es_admin_ff"] is False
            assert body["es_superadmin"] is False
            assert len(body["membresias"]) == 1
            assert body["membresias"][0]["empresa_id"] == str(EMPRESA_A)
            assert body["membresias"][0]["rol"] == "admin"

            lista = await client.get("/superadmin/usuarios", headers=auth)
            assert lista.status_code == 200, lista.text
            creado = next(
                item for item in lista.json() if item["email"] == cliente_email
            )
            assert creado["membresias"][0]["rol"] == "admin"

        owner = create_async_engine(settings.database_url_owner)
        try:
            async with owner.connect() as conn:
                password_hash = await conn.scalar(
                    text(
                        "SELECT password_hash FROM usuario WHERE email = :email"
                    ),
                    {"email": cliente_email},
                )
                assert password_hash is None
        finally:
            await owner.dispose()

        usuario_id = await _id_por_email(cliente_email)
        assert await _auditorias("superadmin_usuario_crear", str(usuario_id)) >= 1
    finally:
        await _limpiar([cliente_email, superadmin_email], [])
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_superadmin_reemplaza_membresias_y_detecta_email_duplicado() -> None:
    await seed()
    sufijo = uuid4().hex
    superadmin_email = f"superadmin-gestion-{sufijo}@example.test"
    usuario_email = f"usuario-gestion-{sufijo}@example.test"
    otro_email = f"otro-gestion-{sufijo}@example.test"
    superadmin_id = await _crear_superadmin(superadmin_email)

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            auth = {"Authorization": f"Bearer {_token(superadmin_id, superadmin_email)}"}
            creado = await client.post(
                "/superadmin/usuarios",
                headers={**auth, "Content-Type": "application/json"},
                json={
                    "email": usuario_email,
                    "nombre": "Usuario Gestionado",
                    "membresias": [
                        {"empresa_id": str(EMPRESA_A), "rol": "cliente"}
                    ],
                },
            )
            assert creado.status_code == 201, creado.text
            usuario_id = creado.json()["id"]

            duplicado = await client.post(
                "/superadmin/usuarios",
                headers={**auth, "Content-Type": "application/json"},
                json={"email": usuario_email.upper(), "nombre": "Duplicado"},
            )
            assert duplicado.status_code == 409

            otro = await client.post(
                "/superadmin/usuarios",
                headers={**auth, "Content-Type": "application/json"},
                json={"email": otro_email, "nombre": "Otro Usuario"},
            )
            assert otro.status_code == 201, otro.text

            cambio_email = await client.patch(
                f"/superadmin/usuarios/{usuario_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={"email": otro_email},
            )
            assert cambio_email.status_code == 409

            actualizado = await client.patch(
                f"/superadmin/usuarios/{usuario_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={
                    "nombre": "Usuario Renombrado",
                    "membresias": [
                        {"empresa_id": str(EMPRESA_B), "rol": "revisor"}
                    ],
                },
            )
            assert actualizado.status_code == 200, actualizado.text
            body = actualizado.json()
            assert body["nombre"] == "Usuario Renombrado"
            assert len(body["membresias"]) == 1
            assert body["membresias"][0]["empresa_id"] == str(EMPRESA_B)
            assert body["membresias"][0]["rol"] == "revisor"

            vaciado = await client.patch(
                f"/superadmin/usuarios/{usuario_id}",
                headers={**auth, "Content-Type": "application/json"},
                json={"membresias": []},
            )
            assert vaciado.status_code == 200, vaciado.text
            assert vaciado.json()["membresias"] == []

        assert await _auditorias("superadmin_usuario", usuario_id) >= 2
    finally:
        await _limpiar([usuario_email, otro_email, superadmin_email], [])
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_admin_cliente_crea_empresa_y_gestiona_roles_operativos() -> None:
    await seed()
    sufijo = uuid4().hex
    superadmin_email = f"superadmin-gestion-{sufijo}@example.test"
    admin_email = f"admin-empresa-{sufijo}@example.test"
    operativo_email = f"operativo-{sufijo}@example.test"
    superadmin_id = await _crear_superadmin(superadmin_email)
    empresa_nueva: UUID | None = None

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            auth_super = {
                "Authorization": f"Bearer {_token(superadmin_id, superadmin_email)}"
            }
            creado_admin = await client.post(
                "/superadmin/usuarios",
                headers={**auth_super, "Content-Type": "application/json"},
                json={
                    "email": admin_email,
                    "nombre": "Admin de Empresa",
                    "membresias": [
                        {"empresa_id": str(EMPRESA_A), "rol": "admin"}
                    ],
                },
            )
            assert creado_admin.status_code == 201, creado_admin.text
            admin_id = UUID(creado_admin.json()["id"])
            auth_admin = {"Authorization": f"Bearer {_token(admin_id, admin_email)}"}

            respuesta_empresa = await client.post(
                "/empresas",
                headers={**auth_admin, "Content-Type": "application/json"},
                json={
                    "ruc": _ruc_unico(),
                    "razon_social": f"Empresa Nueva {sufijo}",
                    "regimen": "RG",
                },
            )
            assert respuesta_empresa.status_code == 201, respuesta_empresa.text
            empresa = respuesta_empresa.json()
            empresa_nueva = UUID(empresa["id"])
            assert "admin" in empresa["roles"]

            empresas = await client.get("/empresas", headers=auth_admin)
            assert empresas.status_code == 200, empresas.text
            ids = {item["id"] for item in empresas.json()}
            assert str(EMPRESA_A) in ids
            assert str(empresa_nueva) in ids
            assert str(EMPRESA_B) not in ids

            assert (
                await _auditorias("empresa_crear", str(empresa_nueva)) >= 1
            )

            creado_operativo = await client.post(
                f"/empresas/{empresa_nueva}/usuarios",
                headers={**auth_admin, "Content-Type": "application/json"},
                json={
                    "email": operativo_email,
                    "nombre": "Usuario Operativo",
                    "rol": "revisor",
                },
            )
            assert creado_operativo.status_code == 201, creado_operativo.text
            operativo = creado_operativo.json()
            assert operativo["rol"] == "revisor"
            operativo_id = operativo["id"]

            cambio_rol = await client.patch(
                f"/empresas/{empresa_nueva}/usuarios/{operativo_id}",
                headers={**auth_admin, "Content-Type": "application/json"},
                json={"rol": "cliente"},
            )
            assert cambio_rol.status_code == 200, cambio_rol.text
            assert cambio_rol.json()["rol"] == "cliente"

            lista_usuarios = await client.get(
                f"/empresas/{empresa_nueva}/usuarios", headers=auth_admin
            )
            assert lista_usuarios.status_code == 200, lista_usuarios.text
            roles = {item["email"]: item["rol"] for item in lista_usuarios.json()}
            assert roles[admin_email] == "admin"
            assert roles[operativo_email] == "cliente"

            intento_admin = await client.post(
                f"/empresas/{empresa_nueva}/usuarios",
                headers={**auth_admin, "Content-Type": "application/json"},
                json={
                    "email": f"otro-admin-{sufijo}@example.test",
                    "nombre": "Otro Admin",
                    "rol": "admin",
                },
            )
            assert intento_admin.status_code == 403

            intento_empresa_ajena = await client.post(
                f"/empresas/{EMPRESA_B}/usuarios",
                headers={**auth_admin, "Content-Type": "application/json"},
                json={
                    "email": f"ajeno-{sufijo}@example.test",
                    "nombre": "Ajeno",
                    "rol": "cliente",
                },
            )
            assert intento_empresa_ajena.status_code == 403

            eliminado = await client.delete(
                f"/empresas/{empresa_nueva}/usuarios/{operativo_id}",
                headers=auth_admin,
            )
            assert eliminado.status_code == 200, eliminado.text
            assert eliminado.json()["ok"] is True

        assert (
            await _auditorias(
                "admin_empresa_usuario_crear", operativo_id
            )
            >= 1
        )
        assert await _auditorias("admin_empresa_usuario", operativo_id) >= 1
        assert (
            await _auditorias("admin_empresa_usuario_eliminar", operativo_id)
            >= 1
        )
    finally:
        await _limpiar(
            [admin_email, operativo_email, superadmin_email],
            [empresa_nueva] if empresa_nueva is not None else [],
        )
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_cliente_no_puede_crear_empresa_ni_gestionar_usuarios() -> None:
    await seed()
    cliente_id = await _id_por_email("cliente@example.test")

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            auth = {"Authorization": f"Bearer {_token(cliente_id, 'cliente@example.test')}"}
            empresa = await client.post(
                "/empresas",
                headers={**auth, "Content-Type": "application/json"},
                json={"ruc": _ruc_unico(), "razon_social": "Empresa No Permitida"},
            )
            assert empresa.status_code == 403

            usuarios = await client.get(
                f"/empresas/{EMPRESA_A}/usuarios", headers=auth
            )
            assert usuarios.status_code == 403
    finally:
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_admin_no_modifica_a_otro_admin() -> None:
    await seed()
    sufijo = uuid4().hex
    superadmin_email = f"superadmin-gestion-{sufijo}@example.test"
    admin_email = f"admin-empresa-{sufijo}@example.test"
    segundo_admin_email = f"admin-dos-{sufijo}@example.test"
    superadmin_id = await _crear_superadmin(superadmin_email)

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            auth_super = {
                "Authorization": f"Bearer {_token(superadmin_id, superadmin_email)}"
            }
            primero = await client.post(
                "/superadmin/usuarios",
                headers={**auth_super, "Content-Type": "application/json"},
                json={
                    "email": admin_email,
                    "nombre": "Admin Uno",
                    "membresias": [
                        {"empresa_id": str(EMPRESA_A), "rol": "admin"}
                    ],
                },
            )
            assert primero.status_code == 201, primero.text
            segundo = await client.post(
                "/superadmin/usuarios",
                headers={**auth_super, "Content-Type": "application/json"},
                json={
                    "email": segundo_admin_email,
                    "nombre": "Admin Dos",
                    "membresias": [
                        {"empresa_id": str(EMPRESA_A), "rol": "admin"}
                    ],
                },
            )
            assert segundo.status_code == 201, segundo.text
            segundo_id = segundo.json()["id"]

            primero_id = UUID(primero.json()["id"])
            auth_admin = {
                "Authorization": f"Bearer {_token(primero_id, admin_email)}"
            }
            intento = await client.patch(
                f"/empresas/{EMPRESA_A}/usuarios/{segundo_id}",
                headers={**auth_admin, "Content-Type": "application/json"},
                json={"rol": "cliente"},
            )
            assert intento.status_code == 403

            intento_eliminar = await client.delete(
                f"/empresas/{EMPRESA_A}/usuarios/{segundo_id}",
                headers=auth_admin,
            )
            assert intento_eliminar.status_code == 403
    finally:
        await _limpiar(
            [admin_email, segundo_admin_email, superadmin_email], []
        )
        await app_engine.dispose()
