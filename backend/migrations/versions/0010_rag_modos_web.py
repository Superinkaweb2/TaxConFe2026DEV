"""rag: permitir los modos enlace y cronograma en la auditoría del chat

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-14 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0010"
down_revision: Union[str, Sequence[str], None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_consulta_ia_modo", "consulta_ia", type_="check")
    op.create_check_constraint(
        "ck_consulta_ia_modo",
        "consulta_ia",
        "modo IN ('redactado', 'extractivo', 'abstencion', 'enlace', 'cronograma')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_consulta_ia_modo", "consulta_ia", type_="check")
    op.execute(
        "UPDATE consulta_ia SET modo = 'abstencion' "
        "WHERE modo IN ('enlace', 'cronograma')"
    )
    op.create_check_constraint(
        "ck_consulta_ia_modo",
        "consulta_ia",
        "modo IN ('redactado', 'extractivo', 'abstencion')",
    )
