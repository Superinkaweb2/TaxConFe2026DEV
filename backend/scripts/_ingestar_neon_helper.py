"""Helper para ingestar_neon.bat. No imprime secretos."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy.engine import make_url


def _normalizar_url(raw: str) -> str:
    url = raw.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    parsed = make_url(url)
    if parsed.get_backend_name() != "postgresql":
        raise SystemExit("La URL debe ser PostgreSQL.")
    query = dict(parsed.query)
    # asyncpg no usa sslmode/channel_binding como psycopg.
    sslmode = str(query.pop("sslmode", "")).lower()
    query.pop("channel_binding", None)
    host = (parsed.host or "").lower()
    local = host in {"localhost", "127.0.0.1", "::1"}
    if "ssl" not in query:
        if sslmode in {"require", "verify-ca", "verify-full"}:
            query["ssl"] = "require"
        elif sslmode in {"disable", "allow", "prefer"}:
            pass
        elif not local:
            # Neon y otros hosts remotos requieren SSL.
            query["ssl"] = "require"
    parsed = parsed.set(drivername="postgresql+asyncpg", query=query)
    return parsed.render_as_string(hide_password=False)


def _url_owner() -> str:
    raw = os.environ.get("DATABASE_URL_OWNER", "").strip()
    if not raw:
        raise SystemExit("Falta DATABASE_URL_OWNER en el entorno del proceso.")
    return _normalizar_url(raw)


def _env_base() -> dict[str, str]:
    env = os.environ.copy()
    env["DATABASE_URL_OWNER"] = _url_owner()
    env.setdefault("ENV", "production")
    env.setdefault("EMBED_PROVIDER", "ollama")
    env.setdefault("EMBED_MODEL", "nomic-embed-text")
    env.setdefault("LLM_PROVIDER", "ollama")
    return env


def cmd_check() -> int:
    env = _env_base()
    # Muestra solo la revision actual; no aplica migraciones.
    return subprocess.run(
        [sys.executable, "-m", "alembic", "current"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        check=False,
    ).returncode


def cmd_ingest() -> int:
    env = _env_base()
    ruta = Path(__file__).resolve().parents[2] / "corpus" / "oficial"
    return subprocess.run(
        [
            sys.executable,
            "scripts/ingestar_corpus.py",
            "--ruta",
            str(ruta),
            "--reiniciar-oficial",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        check=False,
    ).returncode


async def _counts() -> int:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(_url_owner())
    try:
        async with engine.connect() as conn:
            fuentes = (
                await conn.execute(text("select count(*) from fuente_normativa"))
            ).scalar_one()
            chunks = (
                await conn.execute(text("select count(*) from fuente_chunk"))
            ).scalar_one()
        print(f"fuente_normativa={fuentes}")
        print(f"fuente_chunk={chunks}")
        return 0
    finally:
        await engine.dispose()


def cmd_counts() -> int:
    return asyncio.run(_counts())


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in {"check", "ingest", "counts"}:
        print("Uso: _ingestar_neon_helper.py [check|ingest|counts]", file=sys.stderr)
        return 2
    accion = sys.argv[1]
    if accion == "check":
        return cmd_check()
    if accion == "ingest":
        return cmd_ingest()
    return cmd_counts()


if __name__ == "__main__":
    raise SystemExit(main())
