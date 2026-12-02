"""rol app y rls: chullpi_app sin BYPASSRLS, DML y RLS forzado por empresa

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02 17:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.engine import make_url


# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Contexto original en esta migración; leído de la configuración de la app.
# from app.core.config import settings  (se usa en runtime dentro de upgrade)


def _sql_literal(value: str) -> str:
    """Cita un valor textual para una sentencia SQL sin parámetros."""
    return "'" + value.replace("'", "''") + "'"


def _tenant_rls_sql() -> str:
    """Aplica RLS a toda tabla/partición pública con columna empresa_id."""
    return """
    DO $rls$
    DECLARE
        r record;
    BEGIN
        FOR r IN
            SELECT c.oid::regclass AS tabla
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relkind IN ('r', 'p')
              AND EXISTS (
                  SELECT 1
                  FROM pg_attribute a
                  WHERE a.attrelid = c.oid
                    AND a.attname = 'empresa_id'
                    AND a.attnum > 0
                    AND NOT a.attisdropped
              )
        LOOP
            EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', r.tabla);
            EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', r.tabla);
            EXECUTE format('DROP POLICY IF EXISTS tenant_iso ON %s', r.tabla);
            EXECUTE format(
                $fmt$CREATE POLICY tenant_iso ON %s USING (
                    empresa_id = ANY (
                        string_to_array(current_setting('app.empresa_ids', true), ',')::uuid[]
                    )
                )$fmt$,
                r.tabla
            );
        END LOOP;
    END
    $rls$;
    """


def upgrade() -> None:
    """Crea chullpi_app, otorga DML y fuerza aislamiento multi-tenant."""
    from app.core.config import settings

    bind = op.get_bind()
    app_url = make_url(settings.database_url_app)
    app_role = app_url.username or "chullpi_app"
    app_password = app_url.password or ""

    quoted_role = bind.dialect.identifier_preparer.quote(app_role)
    database_name = str(bind.scalar(sa.text("SELECT current_database()")))
    quoted_database = bind.dialect.identifier_preparer.quote(database_name)
    password_literal = _sql_literal(app_password)

    op.execute(
        f"CREATE ROLE {quoted_role} "
        f"LOGIN PASSWORD {password_literal} "
        f"NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS"
    )

    op.execute(f"GRANT CONNECT ON DATABASE {quoted_database} TO {quoted_role}")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {quoted_role}")

    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE "
        f"ON ALL TABLES IN SCHEMA public TO {quoted_role}"
    )
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {quoted_role}")

    # La bitácora es append-only: INSERT permitido; sin UPDATE/DELETE.
    op.execute(
        f"""
        DO $bitacora$
        DECLARE
            r record;
        BEGIN
            FOR r IN
                SELECT c.oid::regclass AS tabla
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND c.relkind IN ('r', 'p')
                  AND (
                      c.relname = 'bitacora'
                      OR c.oid IN (
                          SELECT inhrelid
                          FROM pg_inherits
                          WHERE inhparent = 'public.bitacora'::regclass
                      )
                  )
            LOOP
                EXECUTE format(
                    'REVOKE UPDATE, DELETE ON TABLE %s FROM {quoted_role}',
                    r.tabla
                );
            END LOOP;
        END
        $bitacora$;
        """
    )

    # La app no debe gestionar las migraciones.
    op.execute(f"REVOKE ALL PRIVILEGES ON public.alembic_version FROM {quoted_role}")

    op.execute(_tenant_rls_sql())

    # `empresa` es el nodo raíz del tenant; no tiene columna empresa_id.
    op.execute("ALTER TABLE public.empresa ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.empresa FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_iso ON public.empresa")
    op.execute(
        """
        CREATE POLICY tenant_iso ON public.empresa USING (
            id = ANY (
                string_to_array(current_setting('app.empresa_ids', true), ',')::uuid[]
            )
        )
        """
    )


def downgrade() -> None:
    """Revierte RLS, privilegios y elimina chullpi_app."""
    from app.core.config import settings

    bind = op.get_bind()
    app_url = make_url(settings.database_url_app)
    app_role = app_url.username or "chullpi_app"
    quoted_role = bind.dialect.identifier_preparer.quote(app_role)
    database_name = str(bind.scalar(sa.text("SELECT current_database()")))
    quoted_database = bind.dialect.identifier_preparer.quote(database_name)

    op.execute(
        f"""
        DO $rls$
        DECLARE
            r record;
        BEGIN
            FOR r IN
                SELECT c.oid::regclass AS tabla
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND c.relkind IN ('r', 'p')
                  AND (
                      c.relname = 'empresa'
                      OR EXISTS (
                          SELECT 1
                          FROM pg_attribute a
                          WHERE a.attrelid = c.oid
                            AND a.attname = 'empresa_id'
                            AND a.attnum > 0
                            AND NOT a.attisdropped
                      )
                  )
            LOOP
                EXECUTE format('DROP POLICY IF EXISTS tenant_iso ON %s', r.tabla);
                EXECUTE format('ALTER TABLE %s NO FORCE ROW LEVEL SECURITY', r.tabla);
                EXECUTE format('ALTER TABLE %s DISABLE ROW LEVEL SECURITY', r.tabla);
            END LOOP;
        END
        $rls$;
        """
    )

    op.execute(f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM {quoted_role}")
    op.execute(f"REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM {quoted_role}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {quoted_role}")
    op.execute(f"REVOKE CONNECT ON DATABASE {quoted_database} FROM {quoted_role}")
    op.execute(f"DROP ROLE IF EXISTS {quoted_role}")
