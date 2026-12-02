"""base: extensiones, enums y tablas de empresa, usuario, membresía y período

Revision ID: 0001
Revises:
Create Date: 2026-12-02 16:55:00.139711

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


rol_enum = postgresql.ENUM(
    "admin",
    "especialista",
    "revisor",
    "cliente",
    name="rol_enum",
    create_type=False,
)

severidad_enum = postgresql.ENUM(
    "roja",
    "ambar",
    "verde",
    name="severidad_enum",
    create_type=False,
)


def upgrade() -> None:
    """Crea extensiones, enums y tablas base del modelo multi-tenant."""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")

    op.execute(
        "CREATE TYPE rol_enum AS ENUM "
        "('admin', 'especialista', 'revisor', 'cliente')"
    )
    op.execute("CREATE TYPE severidad_enum AS ENUM ('roja', 'ambar', 'verde')")

    op.create_table(
        "empresa",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("ruc", sa.CHAR(11), nullable=False),
        sa.Column("razon_social", sa.Text(), nullable=False),
        sa.Column("regimen", sa.Text(), nullable=True),
        sa.Column(
            "config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=True,
        ),
        sa.Column("activo", sa.Boolean(), server_default=sa.text("true"), nullable=True),
        sa.Column(
            "creado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ruc", name="uq_empresa_ruc"),
    )

    op.create_table(
        "usuario",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("email", postgresql.CITEXT(), nullable=False),
        sa.Column("nombre", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("mfa_secret", sa.Text(), nullable=True),
        sa.Column(
            "mfa_activo", sa.Boolean(), server_default=sa.text("false"), nullable=True
        ),
        sa.Column(
            "es_admin_ff", sa.Boolean(), server_default=sa.text("false"), nullable=True
        ),
        sa.Column("activo", sa.Boolean(), server_default=sa.text("true"), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email", name="uq_usuario_email"),
    )

    op.create_table(
        "membresia",
        sa.Column("usuario_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rol", rol_enum, nullable=False),
        sa.ForeignKeyConstraint(
            ["empresa_id"], ["empresa.id"], name="fk_membresia_empresa"
        ),
        sa.ForeignKeyConstraint(
            ["usuario_id"], ["usuario.id"], name="fk_membresia_usuario"
        ),
        sa.PrimaryKeyConstraint("usuario_id", "empresa_id"),
    )

    op.create_table(
        "periodo",
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("anio_mes", sa.CHAR(6), nullable=False),
        sa.Column(
            "estado",
            sa.Text(),
            server_default=sa.text("'abierto'"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["empresa_id"], ["empresa.id"], name="fk_periodo_empresa"
        ),
        sa.PrimaryKeyConstraint("empresa_id", "anio_mes"),
    )


def downgrade() -> None:
    """Revierte el esquema base en orden inverso a sus dependencias."""
    op.drop_table("periodo")
    op.drop_table("membresia")
    op.drop_table("usuario")
    op.drop_table("empresa")

    op.execute("DROP TYPE severidad_enum")
    op.execute("DROP TYPE rol_enum")

    op.execute("DROP EXTENSION IF EXISTS citext")
    op.execute("DROP EXTENSION IF EXISTS unaccent")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
    op.execute("DROP EXTENSION IF EXISTS vector")
