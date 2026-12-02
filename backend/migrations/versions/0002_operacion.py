"""operacion: cargas, comprobantes, padron, alertas, calculos y bitacora

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02 17:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _bitacora_partitions() -> list[tuple[str, str, str]]:
    """Particiones mensuales fijas: 2026-12 a 2027-11 (12 meses)."""
    partitions: list[tuple[str, str, str]] = []
    for offset in range(12):
        month_index = 11 + offset
        year = 2026 + month_index // 12
        month = month_index % 12 + 1
        next_index = month_index + 1
        next_year = 2026 + next_index // 12
        next_month = next_index % 12 + 1
        partitions.append(
            (
                f"bitacora_{year}{month:02d}",
                f"{year}-{month:02d}-01 00:00:00+00",
                f"{next_year}-{next_month:02d}-01 00:00:00+00",
            )
        )
    return partitions


def upgrade() -> None:
    """Crea las tablas de operación y sus particiones."""
    op.create_table(
        "carga",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("anio_mes", sa.CHAR(6), nullable=False),
        sa.Column("tipo", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column(
            "estado",
            sa.Text(),
            server_default=sa.text("'pendiente'"),
            nullable=False,
        ),
        sa.Column("filas_ok", sa.Integer(), nullable=True),
        sa.Column("filas_error", sa.Integer(), nullable=True),
        sa.Column("errores", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("subido_por", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "creado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["empresa_id"], ["empresa.id"], name="fk_carga_empresa"),
        sa.ForeignKeyConstraint(
            ["subido_por"], ["usuario.id"], name="fk_carga_subido_por"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "empresa_id", "tipo", "sha256", name="uq_carga_empresa_tipo_sha256"
        ),
    )

    op.create_table(
        "comprobante",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("anio_mes", sa.CHAR(6), nullable=False),
        sa.Column("origen", sa.Text(), nullable=False),
        sa.Column("libro", sa.CHAR(1), nullable=False),
        sa.Column("tipo_cp", sa.CHAR(2), nullable=False),
        sa.Column("serie", sa.Text(), nullable=True),
        sa.Column("numero", sa.Text(), nullable=True),
        sa.Column("fecha_emision", sa.Date(), nullable=True),
        sa.Column("ruc_contraparte", sa.Text(), nullable=True),
        sa.Column(
            "moneda", sa.CHAR(3), server_default=sa.text("'PEN'"), nullable=True
        ),
        sa.Column("tipo_cambio", sa.Numeric(10, 3), nullable=True),
        sa.Column("base_gravada", sa.Numeric(18, 2), nullable=True),
        sa.Column("base_no_gravada", sa.Numeric(18, 2), nullable=True),
        sa.Column("igv", sa.Numeric(18, 2), nullable=True),
        sa.Column("isc", sa.Numeric(18, 2), nullable=True),
        sa.Column("total", sa.Numeric(18, 2), nullable=True),
        sa.Column("detraccion", sa.Numeric(18, 2), nullable=True),
        sa.Column("carga_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("linea_origen", sa.Integer(), nullable=True),
        sa.Column("clave_cruce", sa.Text(), nullable=False),
        sa.Column("extra", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("empresa_id", "id"),
        postgresql_partition_by="HASH (empresa_id)",
    )

    for remainder in range(16):
        op.execute(
            f"CREATE TABLE comprobante_p{remainder} "
            f"PARTITION OF comprobante FOR VALUES WITH "
            f"(MODULUS 16, REMAINDER {remainder})"
        )

    op.create_index(
        "ix_comprobante_empresa_anio_libro_clave",
        "comprobante",
        ["empresa_id", "anio_mes", "libro", "clave_cruce"],
    )

    op.create_table(
        "padron_sunat",
        sa.Column("ruc", sa.CHAR(11), nullable=False),
        sa.Column("razon_social", sa.Text(), nullable=True),
        sa.Column("estado", sa.Text(), nullable=True),
        sa.Column("condicion", sa.Text(), nullable=True),
        sa.Column("no_habido", sa.Boolean(), nullable=True),
        sa.Column("ssco", sa.Boolean(), nullable=True),
        sa.Column("actualizado_en", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("ruc"),
    )

    op.create_table(
        "regla",
        sa.Column("codigo", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("nivel", sa.Text(), nullable=True),
        sa.Column("descripcion", sa.Text(), nullable=False),
        sa.Column("base_legal", sa.Text(), nullable=True),
        sa.Column("activa", sa.Boolean(), server_default=sa.text("true"), nullable=True),
        sa.PrimaryKeyConstraint("codigo", "version"),
    )

    op.create_table(
        "alerta",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("anio_mes", sa.CHAR(6), nullable=False),
        sa.Column("regla_codigo", sa.Text(), nullable=False),
        sa.Column("regla_version", sa.Integer(), nullable=False),
        sa.Column(
            "severidad",
            postgresql.ENUM(
                "roja",
                "ambar",
                "verde",
                name="severidad_enum",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "estado",
            sa.Text(),
            server_default=sa.text("'abierta'"),
            nullable=True,
        ),
        sa.Column("comprobante_id", sa.BigInteger(), nullable=True),
        sa.Column("detalle", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "creada_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_alerta_empresa_anio_severidad_estado",
        "alerta",
        ["empresa_id", "anio_mes", "severidad", "estado"],
    )

    op.create_table(
        "calculo_run",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("anio_mes", sa.CHAR(6), nullable=False),
        sa.Column("formulario", sa.Text(), nullable=False),
        sa.Column("version_motor", sa.Text(), nullable=False),
        sa.Column("hash_inputs", sa.CHAR(64), nullable=False),
        sa.Column("estado", sa.Text(), nullable=True),
        sa.Column(
            "creado_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "empresa_id",
            "anio_mes",
            "formulario",
            "hash_inputs",
            name="uq_calculo_run_empresa_periodo_formulario_hash",
        ),
    )

    op.create_table(
        "casilla_valor",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("casilla", sa.Text(), nullable=False),
        sa.Column("valor", sa.Numeric(18, 2), nullable=False),
        sa.Column("traza", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("override_por", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("override_motivo", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["calculo_run.id"], name="fk_casilla_valor_run"
        ),
        sa.PrimaryKeyConstraint("run_id", "casilla"),
    )

    op.create_table(
        "bitacora",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "ts",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("usuario_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("accion", sa.Text(), nullable=False),
        sa.Column("entidad", sa.Text(), nullable=True),
        sa.Column("entidad_id", sa.Text(), nullable=True),
        sa.Column("antes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("despues", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("hash_prev", sa.CHAR(64), nullable=True),
        sa.Column("hash_actual", sa.CHAR(64), nullable=True),
        sa.PrimaryKeyConstraint("id", "ts"),
        postgresql_partition_by="RANGE (ts)",
    )

    op.execute("CREATE TABLE bitacora_default PARTITION OF bitacora DEFAULT")
    for name, start, end in _bitacora_partitions():
        op.execute(
            f"CREATE TABLE {name} PARTITION OF bitacora "
            f"FOR VALUES FROM ('{start}') TO ('{end}')"
        )

    op.create_table(
        "comunicacion_borrador",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("empresa_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("alerta_id", sa.BigInteger(), nullable=True),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column(
            "generado_por_ia", sa.Boolean(), server_default=sa.text("true"), nullable=True
        ),
        sa.Column(
            "estado", sa.Text(), server_default=sa.text("'borrador'"), nullable=True
        ),
        sa.Column("aprobado_por", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("aprobado_en", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    """Revierte las tablas de operación y sus particiones."""
    op.drop_table("comunicacion_borrador")

    for name, _, _ in reversed(_bitacora_partitions()):
        op.execute(f"DROP TABLE {name}")
    op.execute("DROP TABLE bitacora_default")
    op.drop_table("bitacora")

    op.drop_table("casilla_valor")
    op.drop_table("calculo_run")
    op.drop_table("alerta")
    op.drop_table("regla")
    op.drop_table("padron_sunat")

    for remainder in range(16):
        op.execute(f"DROP TABLE comprobante_p{remainder}")
    op.drop_table("comprobante")

    op.drop_table("carga")
