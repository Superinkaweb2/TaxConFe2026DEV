"""evaluacion de respuestas: propuestas del especialista y revision del supervisor

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-15 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: Union[str, Sequence[str], None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    empresa_id = ANY (
        string_to_array(current_setting('app.empresa_ids', true), ',')::uuid[]
    )
"""


def upgrade() -> None:
    op.create_table(
        "evaluacion_respuesta",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("consulta_ia_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("autor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("accion", sa.Text(), nullable=False),
        sa.Column("estado", sa.Text(), nullable=False),
        sa.Column(
            "respuesta_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("texto_corregido", sa.Text(), nullable=True),
        sa.Column("comentario_autor", sa.Text(), nullable=True),
        sa.Column(
            "version_semantica",
            sa.Text(),
            server_default=sa.text("'v0'"),
            nullable=False,
        ),
        sa.Column(
            "creado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["empresa_id"], ["empresa.id"], name="fk_eval_resp_empresa"),
        sa.ForeignKeyConstraint(
            ["consulta_ia_id"], ["consulta_ia.id"], name="fk_eval_resp_consulta"
        ),
        sa.ForeignKeyConstraint(["autor_id"], ["usuario.id"], name="fk_eval_resp_autor"),
        sa.CheckConstraint(
            "accion IN ('guardar', 'cargar', 'borrar', 'corregir')",
            name="ck_eval_resp_accion",
        ),
        sa.CheckConstraint(
            "estado IN ('pendiente_revision', 'aprobada', 'rechazada', 'desaprobada')",
            name="ck_eval_resp_estado",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_resp_empresa_creado", "evaluacion_respuesta", ["empresa_id", "creado_en"])
    op.create_index("ix_eval_resp_consulta", "evaluacion_respuesta", ["consulta_ia_id"])
    op.create_index("ix_eval_resp_autor", "evaluacion_respuesta", ["autor_id"])

    op.create_table(
        "evaluacion_revision",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("evaluacion_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("supervisor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("comentario", sa.Text(), nullable=True),
        sa.Column(
            "creado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["empresa_id"], ["empresa.id"], name="fk_eval_rev_empresa"),
        sa.ForeignKeyConstraint(
            ["evaluacion_id"],
            ["evaluacion_respuesta.id"],
            name="fk_eval_rev_evaluacion",
        ),
        sa.ForeignKeyConstraint(
            ["supervisor_id"], ["usuario.id"], name="fk_eval_rev_supervisor"
        ),
        sa.CheckConstraint(
            "decision IN ('aprobar', 'rechazar')",
            name="ck_eval_rev_decision",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_rev_empresa_creado", "evaluacion_revision", ["empresa_id", "creado_en"])
    op.create_index("ix_eval_rev_evaluacion", "evaluacion_revision", ["evaluacion_id"])

    for tabla in ("evaluacion_respuesta", "evaluacion_revision"):
        op.execute(f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tabla} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_iso ON {tabla} USING ({TENANT_POLICY}) WITH CHECK ({TENANT_POLICY})"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tabla} TO chullpi_app")


def downgrade() -> None:
    for tabla in ("evaluacion_revision", "evaluacion_respuesta"):
        op.execute(f"DROP POLICY IF EXISTS tenant_iso ON {tabla}")
    op.drop_index("ix_eval_rev_evaluacion", table_name="evaluacion_revision")
    op.drop_index("ix_eval_rev_empresa_creado", table_name="evaluacion_revision")
    op.drop_table("evaluacion_revision")
    op.drop_index("ix_eval_resp_autor", table_name="evaluacion_respuesta")
    op.drop_index("ix_eval_resp_consulta", table_name="evaluacion_respuesta")
    op.drop_index("ix_eval_resp_empresa_creado", table_name="evaluacion_respuesta")
    op.drop_table("evaluacion_respuesta")
