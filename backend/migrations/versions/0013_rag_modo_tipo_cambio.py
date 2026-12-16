"""rag: permitir el modo tipo_cambio en la auditoría del chat

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-16 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0013"
down_revision: Union[str, Sequence[str], None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_consulta_ia_modo", "consulta_ia", type_="check")
    op.create_check_constraint(
        "ck_consulta_ia_modo",
        "consulta_ia",
        "modo IN ('redactado', 'extractivo', 'abstencion', 'enlace', "
        "'cronograma', 'tipo_cambio')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_consulta_ia_modo", "consulta_ia", type_="check")
    op.execute(
        "UPDATE consulta_ia SET modo = 'abstencion' "
        "WHERE modo = 'tipo_cambio'"
    )
    op.create_check_constraint(
        "ck_consulta_ia_modo",
        "consulta_ia",
        "modo IN ('redactado', 'extractivo', 'abstencion', 'enlace', "
        "'cronograma')",
    )
