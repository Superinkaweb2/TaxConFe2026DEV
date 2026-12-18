"""fase C: archivos privados del asistente y fragmentos separados del corpus

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-17 00:00:00.000000

Ninguna tabla escribe en `fuente_chunk`. Los archivos de cliente nunca entran
en la cola de revisión y solo son visibles para su dueño en su conversación.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: Union[str, Sequence[str], None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT = """
    empresa_id = ANY (
        string_to_array(current_setting('app.empresa_ids', true), ',')::uuid[]
    )
"""
OWNER = "owner_id = NULLIF(current_setting('app.usuario_id', true), '')::uuid"
REVISOR = """
    rol_origen = 'especialista'
    AND current_setting('app.rol', true) IN ('revisor', 'admin', 'superadmin')
"""
ESTADOS = (
    "'subido','escaneando','limpio','bloqueado','listo','error',"
    "'aprobado_pendiente_ingesta','pendiente_verificacion'"
)


def upgrade() -> None:
    op.create_table(
        "archivo_subido",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversacion_id", postgresql.UUID(as_uuid=True), nullable=False),
        # Nombre aleatorio (uuid) en almacenamiento; el nombre original solo
        # existe en esta fila y jamás se escribe en logs ni en rutas.
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("nombre_original", sa.Text(), nullable=True),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("extension", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("rol_origen", sa.Text(), nullable=False),
        sa.Column("estado", sa.Text(), nullable=False),
        sa.Column("revision_estado", sa.Text(), nullable=False, server_default="no"),
        sa.Column("motivo", sa.Text(), nullable=True),
        sa.Column("scan_resultado", sa.Text(), nullable=True),
        sa.Column("scan_firmas", sa.Text(), nullable=True),
        sa.Column("scan_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("aprobado_por", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("aprobado_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revisor_comentario", sa.Text(), nullable=True),
        sa.Column("rechazo_motivo", sa.Text(), nullable=True),
        sa.Column("caduca_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("contenido_borrado_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "creado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "actualizado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["empresa_id"], ["empresa.id"], name="fk_archivo_subido_empresa"
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["usuario.id"], name="fk_archivo_subido_owner"
        ),
        sa.ForeignKeyConstraint(
            ["conversacion_id"],
            ["conversacion.id"],
            name="fk_archivo_subido_conversacion",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "empresa_id",
            "owner_id",
            "conversacion_id",
            "sha256",
            name="uq_archivo_subido_idempotencia",
        ),
        sa.CheckConstraint(
            f"estado IN ({ESTADOS})", name="ck_archivo_subido_estado"
        ),
        sa.CheckConstraint(
            "rol_origen IN ('cliente','especialista')",
            name="ck_archivo_subido_rol",
        ),
        sa.CheckConstraint(
            "revision_estado IN ('no','pendiente','aprobado','rechazado',"
            "'pendiente_verificacion')",
            name="ck_archivo_subido_revision",
        ),
        sa.CheckConstraint("size_bytes > 0", name="ck_archivo_subido_tamano"),
    )
    op.create_index(
        "ix_archivo_subido_conversacion_owner",
        "archivo_subido",
        ["empresa_id", "owner_id", "conversacion_id", "creado_en"],
    )
    op.create_index(
        "ix_archivo_subido_cola_revision",
        "archivo_subido",
        ["empresa_id", "revision_estado", "creado_en"],
    )
    op.create_index(
        "ix_archivo_subido_caducidad",
        "archivo_subido",
        ["caduca_en"],
        postgresql_where=sa.text("contenido_borrado_en IS NULL"),
    )

    op.create_table(
        "fragmento_privado",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=True),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversacion_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column(
            "tipo", sa.Text(), nullable=False, server_default="texto"
        ),
        sa.Column("referencia", sa.Text(), nullable=True),
        sa.Column("texto", sa.Text(), nullable=True),
        sa.Column("datos", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('spanish'::regconfig, "
                "public.immutable_unaccent(coalesce(texto, '')))",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("embedding", Vector(768), nullable=True),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column(
            "creado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["upload_id"],
            ["archivo_subido.id"],
            name="fk_fragmento_privado_upload",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "upload_id", "ordinal", name="uq_fragmento_privado_ordinal"
        ),
        sa.CheckConstraint(
            "tipo IN ('texto','tabla')", name="ck_fragmento_privado_tipo"
        ),
    )
    op.execute(
        "CREATE INDEX ix_fragmento_privado_embedding ON fragmento_privado "
        "USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute(
        "CREATE INDEX ix_fragmento_privado_tsv ON fragmento_privado USING gin (tsv)"
    )
    op.create_index(
        "ix_fragmento_privado_scope",
        "fragmento_privado",
        ["empresa_id", "owner_id", "conversacion_id", "upload_id"],
    )

    op.add_column(
        "consulta_ia", sa.Column("archivo_ids", postgresql.ARRAY(postgresql.UUID()), nullable=True)
    )

    # RLS: el dueño ve solo lo suyo; el revisor (con app.rol) ve únicamente
    # archivos de especialistas. Un cliente jamás cumple la política de revisor.
    op.execute("ALTER TABLE archivo_subido ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE archivo_subido FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY archivo_owner ON archivo_subido FOR ALL "
        f"USING ({TENANT} AND {OWNER}) WITH CHECK ({TENANT} AND {OWNER})"
    )
    op.execute(
        f"CREATE POLICY archivo_revisor ON archivo_subido FOR SELECT "
        f"USING ({TENANT} AND ({REVISOR}))"
    )
    op.execute("ALTER TABLE fragmento_privado ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE fragmento_privado FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY fragmento_owner ON fragmento_privado FOR ALL "
        f"USING ({TENANT} AND {OWNER}) WITH CHECK ({TENANT} AND {OWNER})"
    )

    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON public.archivo_subido TO chullpi_app"
    )
    op.execute(
        "GRANT SELECT, INSERT, DELETE ON public.fragmento_privado TO chullpi_app"
    )
    op.execute("GRANT SELECT ON public.archivo_subido TO chullpi_rag")
    op.execute("GRANT SELECT ON public.fragmento_privado TO chullpi_rag")


def downgrade() -> None:
    op.execute("REVOKE ALL PRIVILEGES ON public.fragmento_privado FROM chullpi_rag")
    op.execute("REVOKE ALL PRIVILEGES ON public.archivo_subido FROM chullpi_rag")
    op.execute("REVOKE ALL PRIVILEGES ON public.fragmento_privado FROM chullpi_app")
    op.execute("REVOKE ALL PRIVILEGES ON public.archivo_subido FROM chullpi_app")
    op.execute("DROP POLICY IF EXISTS fragmento_owner ON fragmento_privado")
    op.execute("DROP POLICY IF EXISTS archivo_revisor ON archivo_subido")
    op.execute("DROP POLICY IF EXISTS archivo_owner ON archivo_subido")
    op.drop_column("consulta_ia", "archivo_ids")
    op.drop_table("fragmento_privado")
    op.drop_table("archivo_subido")
