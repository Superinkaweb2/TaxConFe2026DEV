"""fn empresas de usuario para login con RLS en membresia

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-02 17:45:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Crea funcion SECURITY DEFINER y otorga EXECUTE solo a chullpi_app."""
    op.execute(
        """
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
    )

    op.execute(
        "REVOKE ALL ON FUNCTION public.fn_empresas_de_usuario(uuid) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.fn_empresas_de_usuario(uuid) "
        "TO chullpi_app"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.fn_empresas_de_usuario(uuid)")
