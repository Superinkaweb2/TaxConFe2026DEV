"""base rag: metadatos editoriales y rol restringido chullpi_rag

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url


revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _rol_usado_en_otra_base(bind, rol: str) -> bool:
    """Evita borrar un rol del clúster que otra base todavía utiliza."""
    return bool(
        bind.scalar(
            sa.text(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_shdepend d
                    JOIN pg_database db ON db.oid = d.dbid
                    WHERE d.refclassid = 'pg_authid'::regclass
                      AND d.refobjid = (
                          SELECT oid FROM pg_roles WHERE rolname = :rol
                      )
                      AND d.dbid <> 0
                      AND db.datname <> current_database()
                )
                OR EXISTS (
                    SELECT 1
                    FROM pg_database db
                    WHERE db.datname <> current_database()
                      AND db.datdba = (
                          SELECT oid FROM pg_roles WHERE rolname = :rol
                      )
                )
                OR EXISTS (
                    SELECT 1
                    FROM pg_database db
                    WHERE db.datname <> current_database()
                      AND db.datacl IS NOT NULL
                      AND EXISTS (
                          SELECT 1
                          FROM aclexplode(db.datacl) acl
                          WHERE acl.grantee = (
                              SELECT oid FROM pg_roles WHERE rolname = :rol
                          )
                      )
                )
                """
            ),
            {"rol": rol},
        )
    )


def upgrade() -> None:
    from app.core.config import settings

    op.add_column("fuente_normativa", sa.Column("sigla", sa.Text(), nullable=True))
    op.add_column("fuente_normativa", sa.Column("tema", sa.Text(), nullable=True))
    op.add_column("fuente_normativa", sa.Column("postura", sa.Text(), nullable=True))
    op.add_column(
        "fuente_normativa",
        sa.Column(
            "es_prueba",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "fuente_normativa",
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=True,
        ),
    )

    bind = op.get_bind()
    rag_url = make_url(settings.database_url_rag)
    rag_role = rag_url.username or "chullpi_rag"
    rag_password = rag_url.password or ""
    quoted_role = bind.dialect.identifier_preparer.quote(rag_role)
    database_name = str(bind.scalar(sa.text("SELECT current_database()")))
    quoted_database = bind.dialect.identifier_preparer.quote(database_name)

    # El rol pertenece al clúster; crearlo solo si falta permite migrar la base
    # de desarrollo y chullpi_test sin duplicarlo ni cambiar su contraseña.
    op.execute(
        f"""
        DO $rol$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = {_sql_literal(rag_role)}
            ) THEN
                EXECUTE format(
                    'CREATE ROLE %I LOGIN PASSWORD %L '
                    'NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS',
                    {_sql_literal(rag_role)},
                    {_sql_literal(rag_password)}
                );
            END IF;
        END
        $rol$;
        """
    )
    op.execute(f"GRANT CONNECT ON DATABASE {quoted_database} TO {quoted_role}")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {quoted_role}")

    # Se fija explícitamente la lista mínima: no hereda permisos de tablas nuevas.
    op.execute(
        f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM {quoted_role}"
    )
    op.execute(
        f"REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM {quoted_role}"
    )
    for tabla in (
        "fuente_normativa",
        "fuente_chunk",
        "regla",
        "alerta",
        "comprobante",
        "empresa",
    ):
        op.execute(f"GRANT SELECT ON public.{tabla} TO {quoted_role}")
    op.execute(f"GRANT INSERT ON public.consulta_ia TO {quoted_role}")
    op.execute(f"GRANT INSERT ON public.bitacora TO {quoted_role}")
    # La bitácora usa una columna identity; no se otorga acceso a otras secuencias.
    op.execute(
        f"GRANT USAGE, SELECT ON SEQUENCE public.bitacora_id_seq TO {quoted_role}"
    )


def downgrade() -> None:
    from app.core.config import settings

    bind = op.get_bind()
    rag_url = make_url(settings.database_url_rag)
    rag_role = rag_url.username or "chullpi_rag"
    quoted_role = bind.dialect.identifier_preparer.quote(rag_role)
    database_name = str(bind.scalar(sa.text("SELECT current_database()")))
    quoted_database = bind.dialect.identifier_preparer.quote(database_name)

    op.execute(
        f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM {quoted_role}"
    )
    op.execute(
        f"REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM {quoted_role}"
    )
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {quoted_role}")
    op.execute(f"REVOKE CONNECT ON DATABASE {quoted_database} FROM {quoted_role}")

    if _rol_usado_en_otra_base(bind, rag_role):
        op.execute(
            f"""
            DO $proteccion$
            BEGIN
                RAISE NOTICE
                    'Se conserva el rol % porque otra base del cluster lo usa',
                    {_sql_literal(rag_role)};
            END
            $proteccion$;
            """
        )
    else:
        op.execute(f"DROP ROLE IF EXISTS {quoted_role}")

    op.drop_column("fuente_normativa", "metadata")
    op.drop_column("fuente_normativa", "es_prueba")
    op.drop_column("fuente_normativa", "postura")
    op.drop_column("fuente_normativa", "tema")
    op.drop_column("fuente_normativa", "sigla")
