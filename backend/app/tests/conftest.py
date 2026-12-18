"""Aisla toda la suite en la base `chullpi_test`.

Este archivo se importa antes que los módulos de test, por lo que las URLs de
prueba se exportan como variables de entorno ANTES de importar `app`: así
`app.core.config.Settings` y todos los engines que se crean al importar toman
la base de pruebas y nunca la de desarrollo.

Reglas:
- Solo cambia el nombre de la base a `chullpi_test` y el índice de Redis a `/1`.
- La base se crea si no existe y se migra con `alembic upgrade head`.
- NUNCA se ejecuta `alembic downgrade` aquí.
- Si la base activa no es `chullpi_test`, se aborta toda la corrida.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = REPO_ROOT / ".env"

TEST_DB_NAME = "chullpi_test"
TEST_REDIS_DB = "1"

# Valores por defecto equivalentes a app/core/config.py, usados solo si no hay
# `.env` ni variables de entorno.
_DEFAULTS = {
    "DATABASE_URL_OWNER": "postgresql+asyncpg://chullpi:chullpi@localhost:5432/chullpi",
    "DATABASE_URL_APP": "postgresql+asyncpg://chullpi_app:chullpi_app_pw@localhost:5432/chullpi",
    "DATABASE_URL_RAG": "postgresql+asyncpg://chullpi_rag:chullpi_rag_pw@localhost:5432/chullpi",
    "REDIS_URL": "redis://localhost:6379/0",
}


def _leer_env_file(path: Path) -> dict[str, str]:
    """Lee pares KEY=VALUE simples; no requiere importar la app."""
    valores: dict[str, str] = {}
    if not path.exists():
        return valores
    for linea in path.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        valores[clave.strip()] = valor
    return valores


_ENV_FILE_VALUES = _leer_env_file(ENV_FILE)


def _valor_dev(nombre: str) -> str:
    """Prioriza el entorno real, luego `.env`, luego el default del proyecto."""
    return os.environ.get(nombre) or _ENV_FILE_VALUES.get(nombre) or _DEFAULTS[nombre]


def _url_con_base(url: str, nombre_base: str) -> str:
    """Cambia solo el nombre de la base, conservando credenciales y host."""
    return make_url(url).set(database=nombre_base).render_as_string(
        hide_password=False
    )


def _url_redis_con_db(url: str, indice: str) -> str:
    """Cambia solo el índice de base de Redis (por ejemplo /0 -> /1)."""
    partes = urlsplit(url)
    return urlunsplit(
        (partes.scheme, partes.netloc, f"/{indice}", partes.query, partes.fragment)
    )


DATABASE_URL_OWNER_TEST = _url_con_base(
    _valor_dev("DATABASE_URL_OWNER"), TEST_DB_NAME
)
DATABASE_URL_APP_TEST = _url_con_base(_valor_dev("DATABASE_URL_APP"), TEST_DB_NAME)
DATABASE_URL_RAG_TEST = _url_con_base(_valor_dev("DATABASE_URL_RAG"), TEST_DB_NAME)
REDIS_URL_TEST = _url_redis_con_db(_valor_dev("REDIS_URL"), TEST_REDIS_DB)

# Guardia temprana: si la derivación no apunta a chullpi_test, no se ejecuta
# ni un solo test contra otra base.
for _nombre, _url in (
    ("DATABASE_URL_OWNER", DATABASE_URL_OWNER_TEST),
    ("DATABASE_URL_APP", DATABASE_URL_APP_TEST),
    ("DATABASE_URL_RAG", DATABASE_URL_RAG_TEST),
):
    if make_url(_url).database != TEST_DB_NAME:
        raise pytest.UsageError(
            f"ABORTADO: {_nombre} no apunta a {TEST_DB_NAME!r} "
            f"(apunta a {make_url(_url).database!r})."
        )

os.environ["DATABASE_URL_OWNER"] = DATABASE_URL_OWNER_TEST
os.environ["DATABASE_URL_APP"] = DATABASE_URL_APP_TEST
os.environ["DATABASE_URL_RAG"] = DATABASE_URL_RAG_TEST
os.environ["REDIS_URL"] = REDIS_URL_TEST

# Aísla el seed de la configuración local: la suite siempre usa la contraseña
# histórica de desarrollo, aunque el `.env` del usuario defina otra.
os.environ["ENV"] = "development"
os.environ["SEED_PASSWORD"] = "taxconfe-seed-123!"
# La suite conserva cobertura del login local legado; en producción está
# deshabilitado por defecto y la vista solo ofrece Auth0.
os.environ["LOCAL_LOGIN_ENABLED"] = "true"
# Las pruebas no dependen de red salvo las de retrieval web, que la activan
# explícitamente y sustituyen las descargas por dobles locales.
os.environ["WEB_RETRIEVAL_ENABLED"] = "false"
# Fase C: las pruebas usan almacenamiento y antivirus falsos; nunca Modal.
os.environ["ARCHIVOS_STORAGE_BACKEND"] = "fake"
os.environ["ARCHIVOS_SCAN_BACKEND"] = "fake"


async def _crear_base_si_falta() -> None:
    """Conecta a `postgres` con el rol dueño y crea chullpi_test si no existe."""
    admin_url = make_url(DATABASE_URL_OWNER_TEST).set(database="postgres")
    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            existe = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :nombre"),
                {"nombre": TEST_DB_NAME},
            )
            if existe:
                return
            preparer = conn.dialect.identifier_preparer
            base = preparer.quote(TEST_DB_NAME)
            dueno = preparer.quote(make_url(DATABASE_URL_OWNER_TEST).username or "")
            # CREATE DATABASE no puede ir dentro de una transacción.
            await conn.execute(text(f"CREATE DATABASE {base} OWNER {dueno}"))
    finally:
        await admin_engine.dispose()


def _migrar_base_de_pruebas() -> None:
    """Aplica `alembic upgrade head`; jamás downgrade."""
    resultado = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=os.environ.copy(),
        text=True,
        capture_output=True,
    )
    if resultado.returncode != 0:
        pytest.fail(
            "alembic upgrade head falló en la base de pruebas.\n"
            f"STDOUT:\n{resultado.stdout}\nSTDERR:\n{resultado.stderr}"
        )


async def _verificar_base_activa() -> None:
    """Comprueba con SQL que ambos roles ven realmente chullpi_test."""
    for nombre, url in (
        ("dueño", DATABASE_URL_OWNER_TEST),
        ("app", DATABASE_URL_APP_TEST),
        ("rag", DATABASE_URL_RAG_TEST),
    ):
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                actual = await conn.scalar(text("SELECT current_database()"))
        finally:
            await engine.dispose()
        if actual != TEST_DB_NAME:
            pytest.exit(
                f"ABORTADO: la conexión {nombre} usa la base {actual!r}; "
                f"pytest solo puede correr contra {TEST_DB_NAME!r}.",
                returncode=2,
            )


@pytest.fixture(scope="session", autouse=True)
def base_de_pruebas_aislada() -> None:
    """Crea y migra chullpi_test una vez por sesión; no borra la base."""
    asyncio.run(_crear_base_si_falta())
    _migrar_base_de_pruebas()
    asyncio.run(_verificar_base_activa())

    # La app ya puede importarse con seguridad: settings tomó las URLs de prueba.
    from app.core.config import settings

    if (
        make_url(settings.database_url_owner).database != TEST_DB_NAME
        or make_url(settings.database_url_app).database != TEST_DB_NAME
        or make_url(settings.database_url_rag).database != TEST_DB_NAME
    ):
        pytest.exit(
            "ABORTADO: settings no apunta a chullpi_test; "
            f"owner={settings.database_url_owner!r}, app={settings.database_url_app!r}, "
            f"rag={settings.database_url_rag!r}",
            returncode=2,
        )

    yield
