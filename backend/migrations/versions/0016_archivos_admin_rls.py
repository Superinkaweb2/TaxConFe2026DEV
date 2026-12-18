"""fase C (ajuste): retira accesos amplios de admin a archivos privados

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-17 13:00:00.000000

Admin y revisor solo pueden revisar archivos de especialistas mediante la
política restringida de 0014. Ninguno recibe SELECT sobre archivos de clientes
ni sobre sus fragmentos privados.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0016"
down_revision: Union[str, Sequence[str], None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Limpia también bases que hubieran aplicado versiones preliminares.
    op.execute("DROP POLICY IF EXISTS archivo_admin_select ON archivo_subido")
    op.execute("DROP POLICY IF EXISTS fragmento_admin_select ON fragmento_privado")
    op.execute("DROP POLICY IF EXISTS fragmento_admin_delete ON fragmento_privado")
    op.execute("DROP POLICY IF EXISTS archivo_admin_update ON archivo_subido")


def downgrade() -> None:
    # No se restauran políticas que permitirían leer contenido de clientes.
    pass
