"""fase C (ajuste): el revisor puede actualizar archivos de especialistas

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-17 12:00:00.000000

La política de solo SELECT no permite aprobar/rechazar: PostgreSQL evalúa el
UPDATE con las políticas FOR UPDATE. No se concede lectura amplia a admin.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0015"
down_revision: Union[str, Sequence[str], None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONDICION = """
    empresa_id = ANY (
        string_to_array(current_setting('app.empresa_ids', true), ',')::uuid[]
    )
    AND rol_origen = 'especialista'
    AND current_setting('app.rol', true) IN ('revisor', 'admin', 'superadmin')
"""


def upgrade() -> None:
    op.execute(
        f"CREATE POLICY archivo_revisor_update ON archivo_subido FOR UPDATE "
        f"USING ({CONDICION}) WITH CHECK ({CONDICION})"
    )


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS archivo_revisor_update ON archivo_subido"
    )
