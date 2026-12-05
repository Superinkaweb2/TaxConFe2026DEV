"""rag: modo y motivo_modo en la auditoría del chat

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-05 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "consulta_ia",
        sa.Column(
            "modo",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'redactado'"),
        ),
    )
    op.add_column("consulta_ia", sa.Column("motivo_modo", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_consulta_ia_modo",
        "consulta_ia",
        "modo IN ('redactado', 'extractivo', 'abstencion')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_consulta_ia_modo", "consulta_ia", type_="check")
    op.drop_column("consulta_ia", "motivo_modo")
    op.drop_column("consulta_ia", "modo")
