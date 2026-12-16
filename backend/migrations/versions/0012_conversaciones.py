"""conversaciones: historial de chat privado por usuario con RLS y borrado lógico

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-16 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: Union[str, Sequence[str], None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# La RLS exige empresa autorizada y propietario de la conversación. El
# contexto de la sesión se fija con SET LOCAL app.empresa_ids/app.usuario_id.
OWNER_TENANT_POLICY = """
    empresa_id = ANY (
        string_to_array(current_setting('app.empresa_ids', true), ',')::uuid[]
    )
    AND owner_id = NULLIF(current_setting('app.usuario_id', true), '')::uuid
"""


def upgrade() -> None:
    op.create_table(
        "conversacion",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("titulo", sa.Text(), nullable=False),
        sa.Column(
            "creada_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "actualizada_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("eliminada_en", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["empresa_id"], ["empresa.id"], name="fk_conversacion_empresa"
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["usuario.id"], name="fk_conversacion_owner"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        "CREATE INDEX ix_conversacion_empresa_owner_actualizada "
        "ON conversacion (empresa_id, owner_id, actualizada_en DESC, id DESC) "
        "WHERE eliminada_en IS NULL"
    )

    op.add_column(
        "consulta_ia",
        sa.Column(
            "conversacion_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "fk_consulta_ia_conversacion",
        "consulta_ia",
        "conversacion",
        ["conversacion_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_consulta_ia_conversacion_orden",
        "consulta_ia",
        ["conversacion_id", "creado_en", "id"],
    )

    op.execute("ALTER TABLE conversacion ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE conversacion FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_owner ON conversacion "
        f"USING ({OWNER_TENANT_POLICY}) WITH CHECK ({OWNER_TENANT_POLICY})"
    )

    # Grants mínimos:
    # - chullpi_rag: el chat usa este rol para validar/leer su historial
    #   (SELECT consulta_ia y conversacion), crear la conversación si falta
    #   (INSERT) y actualizar solo la marca de orden al añadir un mensaje.
    #   No recibe UPDATE de título/borrado ni DELETE.
    # - chullpi_app: la API usa este rol para listar/leer sus conversaciones
    #   (SELECT) y renombrar o hacer borrado lógico (UPDATE limitado a esas
    #   columnas). No recibe INSERT ni DELETE físico.
    op.execute("GRANT SELECT ON public.consulta_ia TO chullpi_rag")
    op.execute("GRANT SELECT, INSERT ON public.conversacion TO chullpi_rag")
    op.execute(
        "GRANT UPDATE (actualizada_en) ON public.conversacion TO chullpi_rag"
    )
    op.execute("GRANT SELECT ON public.conversacion TO chullpi_app")
    op.execute(
        "GRANT UPDATE (titulo, actualizada_en, eliminada_en) "
        "ON public.conversacion TO chullpi_app"
    )


def downgrade() -> None:
    op.execute("REVOKE SELECT ON public.consulta_ia FROM chullpi_rag")
    op.execute("REVOKE ALL PRIVILEGES ON public.conversacion FROM chullpi_rag")
    op.execute("REVOKE ALL PRIVILEGES ON public.conversacion FROM chullpi_app")
    op.execute("DROP POLICY IF EXISTS tenant_owner ON conversacion")

    op.drop_index("ix_consulta_ia_conversacion_orden", table_name="consulta_ia")
    op.drop_constraint(
        "fk_consulta_ia_conversacion", "consulta_ia", type_="foreignkey"
    )
    op.drop_column("consulta_ia", "conversacion_id")
    op.execute("DROP INDEX IF EXISTS ix_conversacion_empresa_owner_actualizada")
    op.drop_table("conversacion")
