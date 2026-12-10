"""Seed de datos ficticios para desarrollo. Requiere DATABASE_URL_OWNER."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from uuid import UUID

# Permite `python scripts/seed.py` ademas de `python -m scripts.seed`.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402

SEED_PASSWORD_DEFAULT = "taxconfe-seed-123!"

SEED_EMPRESAS: list[dict[str, object]] = [
    {
        "id": UUID("00000000-0000-4000-8000-000000000001"),
        "ruc": "20000000001",
        "razon_social": "Empresa de Prueba 01",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000002"),
        "ruc": "20000000002",
        "razon_social": "Empresa de Prueba 02",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000003"),
        "ruc": "20000000003",
        "razon_social": "Empresa de Prueba 03",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000004"),
        "ruc": "20000000004",
        "razon_social": "Empresa de Prueba 04",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000005"),
        "ruc": "20000000005",
        "razon_social": "Empresa de Prueba 05",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000006"),
        "ruc": "20000000006",
        "razon_social": "Empresa de Prueba 06",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000007"),
        "ruc": "20000000007",
        "razon_social": "Empresa de Prueba 07",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000008"),
        "ruc": "20000000008",
        "razon_social": "Empresa de Prueba 08",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000009"),
        "ruc": "20000000009",
        "razon_social": "Empresa de Prueba 09",
    },
]

SEED_USUARIOS: list[dict[str, object]] = [
    {
        "id": UUID("00000000-0000-4000-8000-000000000101"),
        "email": "admin@example.test",
        "nombre": "Admin FF de prueba",
        "es_admin_ff": True,
        "rol": "admin",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000102"),
        "email": "especialista@example.test",
        "nombre": "Especialista de prueba",
        "es_admin_ff": False,
        "rol": "especialista",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000103"),
        "email": "revisor@example.test",
        "nombre": "Revisor de prueba",
        "es_admin_ff": False,
        "rol": "revisor",
    },
    {
        "id": UUID("00000000-0000-4000-8000-000000000104"),
        "email": "cliente@example.test",
        "nombre": "Cliente de prueba",
        "es_admin_ff": False,
        "rol": "cliente",
    },
]


def _resolver_password() -> str:
    """Obtiene la contraseña del seed; exige ENV=development para el fallback."""
    if settings.seed_password:
        return settings.seed_password
    if settings.environment.strip().lower() == "development":
        print(
            "AVISO: SEED_PASSWORD no está definida; se usa la contraseña de "
            "desarrollo porque ENV=development.",
            file=sys.stderr,
        )
        return SEED_PASSWORD_DEFAULT
    raise SystemExit(
        "ERROR: SEED_PASSWORD no está definida y ENV no es 'development'. "
        "Define SEED_PASSWORD en .env o en el entorno antes de ejecutar el seed."
    )


async def seed() -> None:
    """Inserta datos semilla de forma idempotente usando el rol dueño."""
    password_hash = hash_password(_resolver_password())

    owner_engine = create_async_engine(settings.database_url_owner)
    try:
        async with owner_engine.begin() as conn:
            empresa_ids: list[UUID] = []

            for empresa in SEED_EMPRESAS:
                await conn.execute(
                    text(
                        """
                        INSERT INTO empresa (id, ruc, razon_social)
                        VALUES (:id, :ruc, :razon_social)
                        ON CONFLICT (ruc) DO NOTHING
                        """
                    ),
                    empresa,
                )
                empresa_id = (
                    await conn.execute(
                        text("SELECT id FROM empresa WHERE ruc = :ruc"),
                        {"ruc": empresa["ruc"]},
                    )
                ).scalar_one()
                empresa_ids.append(UUID(str(empresa_id)))

            usuario_ids: list[UUID] = []
            for usuario in SEED_USUARIOS:
                await conn.execute(
                    text(
                        """
                        INSERT INTO usuario (
                            id, email, nombre, password_hash,
                            mfa_secret, mfa_activo, es_admin_ff, activo
                        )
                        VALUES (
                            :id, :email, :nombre, :password_hash,
                            NULL, false, :es_admin_ff, true
                        )
                        -- Mantiene la contraseña de seed alineada con la demo
                        -- aunque el usuario ya exista de una ejecución previa.
                        ON CONFLICT (email) DO UPDATE
                        SET password_hash = EXCLUDED.password_hash
                        """
                    ),
                    {
                        key: value
                        for key, value in usuario.items()
                        if key != "rol"
                    }
                    | {"password_hash": password_hash},
                )
                usuario_id = (
                    await conn.execute(
                        text("SELECT id FROM usuario WHERE email = :email"),
                        {"email": usuario["email"]},
                    )
                ).scalar_one()
                usuario_ids.append(UUID(str(usuario_id)))

            admin_id = usuario_ids[0]
            especialista_id = usuario_ids[1]
            revisor_id = usuario_ids[2]
            cliente_id = usuario_ids[3]

            # Admin FF ve todas las empresas; ademas recibe rol admin por membresia.
            for empresa_id in empresa_ids:
                await conn.execute(
                    text(
                        """
                        INSERT INTO membresia (usuario_id, empresa_id, rol)
                        VALUES (:usuario_id, :empresa_id, 'admin')
                        ON CONFLICT (usuario_id, empresa_id)
                        DO UPDATE SET rol = EXCLUDED.rol
                        """
                    ),
                    {"usuario_id": admin_id, "empresa_id": empresa_id},
                )

            # Ejemplos de membresias por rol para desarrollo.
            primera_empresa = empresa_ids[0]
            for usuario_id, rol in (
                (especialista_id, "especialista"),
                (revisor_id, "revisor"),
                (cliente_id, "cliente"),
            ):
                await conn.execute(
                    text(
                        """
                        INSERT INTO membresia (usuario_id, empresa_id, rol)
                        VALUES (:usuario_id, :empresa_id, :rol)
                        ON CONFLICT (usuario_id, empresa_id)
                        DO UPDATE SET rol = EXCLUDED.rol
                        """
                    ),
                    {
                        "usuario_id": usuario_id,
                        "empresa_id": primera_empresa,
                        "rol": rol,
                    },
                )
    finally:
        await owner_engine.dispose()


def main() -> None:
    asyncio.run(seed())
    print("Seed ejecutado de forma idempotente.")


if __name__ == "__main__":
    main()
