"""Validación opcional de ID tokens Auth0; no modifica autorización local."""

from __future__ import annotations

from typing import Any

import httpx
from jose import jwk, jwt

from app.core.config import settings

AUTH0_ALGORITHM = "RS256"


def _auth0_base() -> str:
    """Normaliza el domain y exige HTTPS para comunicarse con Auth0."""
    raw = settings.auth0_domain.strip()
    if not raw:
        raise ValueError("AUTH0_DOMAIN no está configurado.")
    if not raw.startswith(("https://", "http://")):
        raw = f"https://{raw}"
    if raw.startswith("http://"):
        raise ValueError("AUTH0_DOMAIN debe usar HTTPS.")
    return raw.rstrip("/")


def auth0_issuer() -> str:
    """Issuer exacto emitido por Auth0, con barra final."""
    return _auth0_base() + "/"


def auth0_jwks_url() -> str:
    return _auth0_base() + "/.well-known/jwks.json"


async def _descargar_jwks() -> dict[str, Any]:
    """Descarga el conjunto público de claves de firma de Auth0."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        respuesta = await client.get(
            auth0_jwks_url(), headers={"Accept": "application/json"}
        )
        respuesta.raise_for_status()
        datos = respuesta.json()
    if not isinstance(datos, dict):
        raise ValueError("JWKS de Auth0 no es un objeto.")
    return datos


async def verificar_auth0_id_token(token: str) -> dict[str, Any]:
    """Verifica firma, issuer, audience, vigencia y email verificado."""
    if not settings.auth0_domain.strip() or not settings.auth0_client_id.strip():
        raise ValueError("Auth0 no está configurado.")

    try:
        encabezado = jwt.get_unverified_header(token)
        if encabezado.get("alg") != AUTH0_ALGORITHM:
            raise ValueError("Algoritmo de firma no permitido.")
        kid = encabezado.get("kid")
        if not isinstance(kid, str) or not kid:
            raise ValueError("El token no indica kid.")

        jwks = await _descargar_jwks()
        claves = jwks.get("keys")
        if not isinstance(claves, list):
            raise ValueError("JWKS de Auth0 no contiene claves.")

        clave_jwk = next(
            (
                clave
                for clave in claves
                if isinstance(clave, dict)
                and clave.get("kid") == kid
                and clave.get("kty") == "RSA"
            ),
            None,
        )
        if clave_jwk is None:
            raise ValueError("No se encontró la clave de firma.")
        if clave_jwk.get("alg") not in (None, AUTH0_ALGORITHM):
            raise ValueError("La clave no permite RS256.")
        if clave_jwk.get("use") not in (None, "sig"):
            raise ValueError("La clave no es de firma.")

        clave_publica = jwk.construct(clave_jwk, AUTH0_ALGORITHM).to_pem()
        claims = jwt.decode(
            token,
            clave_publica,
            algorithms=[AUTH0_ALGORITHM],
            audience=settings.auth0_client_id.strip(),
            issuer=auth0_issuer(),
            options={
                "require_exp": True,
                "require_iat": True,
                "require_aud": True,
                "require_iss": True,
                "require_sub": True,
            },
        )

        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub:
            raise ValueError("El token no contiene sub.")
        email = claims.get("email")
        if not isinstance(email, str) or not email.strip():
            raise ValueError("El token no contiene email.")
        if claims.get("email_verified") is not True:
            raise ValueError("El email no está verificado.")

        audience = claims.get("aud")
        if isinstance(audience, list) and len(audience) > 1:
            if claims.get("azp") != settings.auth0_client_id.strip():
                raise ValueError("El authorized party no coincide.")

        return claims
    except Exception as exc:
        # No exponer detalles de firma, claves, issuer o proveedor al cliente.
        raise ValueError("Token Auth0 inválido.") from exc
