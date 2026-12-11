"""Superadministrador interno con permiso para gestionar administradores.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-10 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, Sequence[str], None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


FUNCION_CON_SUPERADMIN = """
CREATE OR REPLACE FUNCTION public.fn_empresas_de_usuario(p_usuario_id uuid)
RETURNS setof uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT empresa_id
    FROM public.membresia
    WHERE usuario_id = p_usuario_id

    UNION

    SELECT e.id
    FROM public.empresa e
    WHERE EXISTS (
        SELECT 1
        FROM public.usuario u
        WHERE u.id = p_usuario_id
          AND (u.es_admin_ff = true OR u.es_superadmin = true)
    )

    ORDER BY empresa_id;
$$
"""


FUNCION_ORIGINAL = """
CREATE OR REPLACE FUNCTION public.fn_empresas_de_usuario(p_usuario_id uuid)
RETURNS setof uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT empresa_id
    FROM public.membresia
    WHERE usuario_id = p_usuario_id

    UNION

    SELECT e.id
    FROM public.empresa e
    WHERE EXISTS (
        SELECT 1
        FROM public.usuario u
        WHERE u.id = p_usuario_id
          AND u.es_admin_ff = true
    )

    ORDER BY empresa_id;
$$
"""


def upgrade() -> None:
    op.add_column(
        "usuario",
        sa.Column(
            "es_superadmin",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.execute(FUNCION_CON_SUPERADMIN)


def downgrade() -> None:
    op.execute(FUNCION_ORIGINAL)
    op.drop_column("usuario", "es_superadmin")
