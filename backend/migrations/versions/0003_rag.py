"""rag: fuentes normativas, chunks con embedding y auditoria de consultas

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02 17:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from pgvector.sqlalchemy import Vector


# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Crea el corpus normativo y las tablas de auditoría del RAG."""
    # unaccent es STABLE en PostgreSQL; una columna generada exige IMMUTABLE.
    op.execute(
        """
        CREATE FUNCTION public.immutable_unaccent(text) RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
        AS $$ SELECT public.unaccent('public.unaccent', $1) $$
        """
    )

    op.create_table(
        "fuente_normativa",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("nivel", sa.SmallInteger(), nullable=False),
        sa.Column("tipo", sa.Text(), nullable=False),
        sa.Column("titulo", sa.Text(), nullable=False),
        sa.Column("numero", sa.Text(), nullable=True),
        sa.Column("emisor", sa.Text(), nullable=True),
        sa.Column("fecha_publicacion", sa.Date(), nullable=True),
        sa.Column("vigente_desde", sa.Date(), nullable=True),
        sa.Column("vigente_hasta", sa.Date(), nullable=True),
        sa.Column("url_oficial", sa.Text(), nullable=True),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column(
            "citable",
            sa.Boolean(),
            sa.Computed("nivel <= 4", persisted=True),
            nullable=True,
        ),
        sa.Column(
            "estado",
            sa.Text(),
            server_default=sa.text("'vigente'"),
            nullable=True,
        ),
        sa.CheckConstraint(
            "nivel BETWEEN 1 AND 5", name="ck_fuente_normativa_nivel"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sha256", name="uq_fuente_normativa_sha256"),
    )

    op.create_table(
        "fuente_chunk",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("fuente_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("referencia", sa.Text(), nullable=True),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("nivel", sa.SmallInteger(), nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('spanish'::regconfig, "
                "public.immutable_unaccent(texto))",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("embedding", Vector(768), nullable=True),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["fuente_id"], ["fuente_normativa.id"], name="fk_fuente_chunk_fuente"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "fuente_id", "ordinal", name="uq_fuente_chunk_fuente_ordinal"
        ),
    )

    op.execute(
        "CREATE INDEX ix_fuente_chunk_embedding_hnsw "
        "ON fuente_chunk USING hnsw (embedding vector_cosine_ops)"
    )
    op.create_index(
        "ix_fuente_chunk_tsv",
        "fuente_chunk",
        ["tsv"],
        postgresql_using="gin",
    )

    op.create_table(
        "consulta_ia",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("usuario_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("pregunta", sa.Text(), nullable=True),
        sa.Column("respuesta", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("chunk_ids", postgresql.ARRAY(sa.BigInteger()), nullable=True),
        sa.Column("abstuvo", sa.Boolean(), nullable=True),
        sa.Column("conflicto", sa.Boolean(), nullable=True),
        sa.Column("modelo", sa.Text(), nullable=True),
        sa.Column(
            "creado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    """Revierte las tablas del RAG y la función auxiliar de unaccent."""
    op.drop_table("consulta_ia")
    op.drop_table("fuente_chunk")
    op.drop_table("fuente_normativa")
    op.execute("DROP FUNCTION IF EXISTS public.immutable_unaccent(text)")
