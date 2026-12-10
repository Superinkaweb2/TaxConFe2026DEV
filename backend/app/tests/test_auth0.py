"""Auth0 opcional: identidad externa sin relajar autorización local."""

from __future__ import annotations

import base64
import time
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwt
from sqlalchemy import text

import app.api.auth as auth_module
import app.core.auth0 as auth0_module
from app.api.auth import _set_local_empresa_ids
from app.core.config import settings
from app.core.db import async_session
from app.core.db import engine as app_engine
from app.core.security import decode_access_token
from app.main import app
from scripts.seed import seed

KID = "test-auth0-key"
EMPRESA_A = "00000000-0000-4000-8000-000000000001"


def _b64u(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _claves() -> tuple[str, dict[str, str]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public_numbers = private_key.public_key().public_numbers()
    jwk_public = {
        "kty": "RSA",
        "kid": KID,
        "use": "sig",
        "alg": "RS256",
        "n": _b64u(public_numbers.n),
        "e": _b64u(public_numbers.e),
    }
    return private_pem, jwk_public


def _claims(**overrides: Any) -> dict[str, Any]:
    ahora = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://tenant.auth0.com/",
        "sub": "auth0|123456",
        "aud": "client-id",
        "iat": ahora - 10,
        "exp": ahora + 3600,
        "email": "revisor@example.test",
        "email_verified": True,
    }
    claims.update(overrides)
    return claims


def _token(private_pem: str, claims: dict[str, Any], kid: str = KID) -> str:
    return jwt.encode(
        claims,
        private_pem,
        algorithm="RS256",
        headers={"kid": kid},
    )


@pytest.fixture
def auth0_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth0_domain", "tenant.auth0.com")
    monkeypatch.setattr(settings, "auth0_client_id", "client-id")


@pytest.fixture
def auth0_jwks(monkeypatch: pytest.MonkeyPatch, auth0_settings: None) -> str:
    private_pem, jwk_public = _claves()

    async def fake_jwks() -> dict[str, Any]:
        return {"keys": [jwk_public]}

    monkeypatch.setattr(auth0_module, "_descargar_jwks", fake_jwks)
    return private_pem


@pytest.mark.asyncio
async def test_auth0_token_valido(auth0_jwks: str) -> None:
    token = _token(auth0_jwks, _claims())
    claims = await auth0_module.verificar_auth0_id_token(token)
    assert claims["sub"] == "auth0|123456"
    assert claims["email"] == "revisor@example.test"
    assert claims["email_verified"] is True


@pytest.mark.asyncio
async def test_auth0_rechaza_claims_invalidos(auth0_jwks: str) -> None:
    ahora = int(time.time())
    variantes = [
        {"aud": "otro-client"},
        {"iss": "https://otro.auth0.com/"},
        {"exp": ahora - 60, "iat": ahora - 120},
        {"email_verified": False},
        {"email_verified": "true"},
        {"email": ""},
        {"sub": ""},
    ]
    for overrides in variantes:
        token = _token(auth0_jwks, _claims(**overrides))
        with pytest.raises(ValueError):
            await auth0_module.verificar_auth0_id_token(token)


@pytest.mark.asyncio
async def test_auth0_rechaza_firma_y_kid_invalidos(auth0_jwks: str) -> None:
    otra_privada, _ = _claves()
    token_firma_mala = _token(otra_privada, _claims())
    token_kid_malo = _token(auth0_jwks, _claims(), kid="kid-inexistente")

    for token in (token_firma_mala, token_kid_malo):
        with pytest.raises(ValueError):
            await auth0_module.verificar_auth0_id_token(token)


@pytest.mark.asyncio
async def test_auth0_rechaza_algoritmo_inseguro(auth0_settings: None) -> None:
    token = jwt.encode(_claims(), "secreto", algorithm="HS256", headers={"kid": KID})
    with pytest.raises(ValueError):
        await auth0_module.verificar_auth0_id_token(token)


@pytest.mark.asyncio
async def test_auth0_login_vincula_usuario_local_sin_escalar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed()

    async def fake_verificar(id_token: str) -> dict[str, Any]:
        assert id_token == "token-auth0"
        return {
            "sub": "auth0|123456",
            "email": "REVISOR@EXAMPLE.TEST",
            "email_verified": True,
            # Claims externos que NUNCA deben conceder permisos.
            "es_admin_ff": True,
            "roles": ["admin"],
            "empresa_id": EMPRESA_A,
        }

    monkeypatch.setattr(auth_module, "verificar_auth0_id_token", fake_verificar)

    async with async_session() as session:
        async with session.begin():
            resultado = await session.execute(
                text(
                    """
                    SELECT id::text, es_admin_ff
                    FROM usuario
                    WHERE email = 'revisor@example.test'
                    """
                )
            )
            local = resultado.mappings().one()
    assert local["es_admin_ff"] is False

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                "/auth/auth0", json={"id_token": "token-auth0"}
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["token_type"] == "bearer"

        claims = decode_access_token(body["access_token"])
        assert claims["sub"] == local["id"]
        assert claims["sub"] != "auth0|123456"
        assert claims["email"] == "revisor@example.test"
        assert claims["es_admin_ff"] is False
        assert "roles" not in claims
        assert "empresa_id" not in claims
    finally:
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_auth0_no_crea_usuario_ni_acepta_inactivo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed()

    async def fake_verificar(_id_token: str) -> dict[str, Any]:
        return {"email": "nuevo@example.test", "email_verified": True}

    monkeypatch.setattr(auth_module, "verificar_auth0_id_token", fake_verificar)

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            inexistente = await client.post(
                "/auth/auth0", json={"id_token": "x"}
            )
            assert inexistente.status_code == 401

            async with async_session() as session:
                async with session.begin():
                    await session.execute(
                        text(
                            """
                            INSERT INTO usuario (
                                email, nombre, password_hash, activo
                            ) VALUES (
                                'nuevo@example.test', 'No debe entrar', NULL, false
                            )
                            ON CONFLICT (email) DO UPDATE SET activo = false
                            """
                        )
                    )
            inactivo = await client.post("/auth/auth0", json={"id_token": "x"})
            assert inactivo.status_code == 401
    finally:
        async with async_session() as session:
            async with session.begin():
                await session.execute(
                    text("DELETE FROM usuario WHERE email = 'nuevo@example.test'")
                )
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_set_local_empresa_ids_vacio_no_falla() -> None:
    """Sin membresías, RLS recibe una lista UUID vacía, no un RESET inválido."""
    try:
        async with async_session() as session:
            async with session.begin():
                await _set_local_empresa_ids(session, [])
                resultado = await session.execute(
                    text(
                        """
                        SELECT string_to_array(
                            current_setting('app.empresa_ids', true), ','
                        )::uuid[] AS empresa_ids
                        """
                    )
                )
                assert resultado.scalar_one() == []
    finally:
        await app_engine.dispose()
