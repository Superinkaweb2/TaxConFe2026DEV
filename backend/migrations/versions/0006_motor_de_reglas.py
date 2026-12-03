"""motor de reglas: alerta.clave/run_id, cruce_run, RLS y permisos

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    empresa_id = ANY (
        string_to_array(current_setting('app.empresa_ids', true), ',')::uuid[]
    )
"""


def upgrade() -> None:
    op.create_table(
        "cruce_run",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("anio_mes", sa.CHAR(6), nullable=False),
        sa.Column("estado", sa.Text(), server_default=sa.text("'pendiente'"), nullable=False),
        sa.Column("version_motor", sa.Text(), nullable=False),
        sa.Column("cargas_usadas", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("resumen", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("creado_en", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )

    # `alerta` ya existe; preservar filas antiguas sin inventar clave ni base legal.
    op.add_column("alerta", sa.Column("clave", sa.Text(), nullable=True))
    op.add_column("alerta", sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.execute("UPDATE alerta SET clave = 'legacy:' || id::text WHERE clave IS NULL")
    op.alter_column("alerta", "clave", nullable=False)
    op.create_foreign_key("fk_alerta_run", "alerta", "cruce_run", ["run_id"], ["id"])
    op.create_unique_constraint(
        "uq_alerta_empresa_periodo_regla_clave",
        "alerta",
        ["empresa_id", "anio_mes", "regla_codigo", "clave"],
    )

    op.execute("ALTER TABLE cruce_run ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE cruce_run FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_iso ON cruce_run USING ({TENANT_POLICY}) WITH CHECK ({TENANT_POLICY})")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON cruce_run TO chullpi_app")

    # `base_legal` permanece NULL hasta que FF la proporcione.
    op.execute("COMMENT ON COLUMN regla.base_legal IS 'NULL hasta que FF proporcione base legal; no inventar citas'")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_iso ON cruce_run")
    op.drop_constraint("uq_alerta_empresa_periodo_regla_clave", "alerta", type_="unique")
    op.drop_constraint("fk_alerta_run", "alerta", type_="foreignkey")
    op.drop_column("alerta", "run_id")
    op.drop_column("alerta", "clave")
    op.drop_table("cruce_run")
