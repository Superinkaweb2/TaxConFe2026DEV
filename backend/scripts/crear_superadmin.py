"""Crea o reactiva superadmins internos por email (bootstrap de la demo).

No se usa para el login normal: Auth0 autentica y este registro solo habilita
la autorización interna. Deja constancia en `bitacora`.

Uso:
    python scripts/crear_superadmin.py --emails correo1@dominio,correo2@dominio
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.core.config import settings  # noqa: E402

CORREOS_PROHIBIDOS = {"msolis@superinka.com", "ssmithcdn26@gmail.com"}


async def crear_superadmins(correos: list[str]) -> None:
    engine = create_async_engine(settings.database_url_owner)
    try:
        async with engine.begin() as conn:
            for correo in correos:
                email = correo.strip().lower()
                if not email:
                    continue
                if email in CORREOS_PROHIBIDOS:
                    raise SystemExit(
                        f"No se permite crear el superadmin {email}."
                    )

                usuario_id = (
                    await conn.execute(
                        text(
                            """
                            INSERT INTO usuario (
                                email, nombre, password_hash,
                                es_admin_ff, es_superadmin, activo
                            )
                            VALUES (
                                :email, 'Superadmin', NULL,
                                true, true, true
                            )
                            ON CONFLICT (email) DO UPDATE
                            SET es_admin_ff = true,
                                es_superadmin = true,
                                activo = true
                            RETURNING id::text
                            """
                        ),
                        {"email": email},
                    )
                ).scalar_one()

                import json as _json
                despues_json = _json.dumps({"email": email})
                await conn.execute(
                    text(
                        """
                        INSERT INTO bitacora (
                            usuario_id, accion, entidad, entidad_id, despues
                        )
                        VALUES (
                            CAST(:uid AS uuid),
                            'usuario.superadmin_creado',
                            'usuario',
                            CAST(:uid AS uuid),
                            CAST(:despues AS jsonb)
                        )
                        """
                    ),
                    {"uid": usuario_id, "despues": despues_json},
                )
                print(f"Superadmin listo: {email} ({usuario_id})")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Crea o reactiva superadmins internos por email."
    )
    parser.add_argument(
        "--emails",
        required=True,
        help="Lista separada por comas de correos Auth0.",
    )
    args = parser.parse_args()
    correos = [correo for correo in args.emails.split(",") if correo.strip()]
    if not correos:
        raise SystemExit("Debes indicar al menos un correo.")
    asyncio.run(crear_superadmins(correos))


if __name__ == "__main__":
    main()
