"""fase C: caducidad privada mediante SECURITY DEFINER acotado

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-17 16:00:00.000000

La API invoca la función con chullpi_app. La función no devuelve texto ni datos
de archivos: solo devuelve los identificadores y claves necesarios para borrar
los objetos externos ya caducados.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0017"
down_revision: Union[str, Sequence[str], None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FUNCION = "public.caducar_archivos_privados()"


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.caducar_archivos_privados()
        RETURNS TABLE (upload_id uuid, storage_key text)
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $funcion$
            WITH vencidos AS MATERIALIZED (
                SELECT a.id, a.storage_key
                FROM public.archivo_subido a
                WHERE a.caduca_en < now()
                  AND a.contenido_borrado_en IS NULL
                FOR UPDATE SKIP LOCKED
            ), fragmentos_borrados AS (
                DELETE FROM public.fragmento_privado f
                USING vencidos v
                WHERE f.upload_id = v.id
            ), archivos_marcados AS (
                UPDATE public.archivo_subido a
                SET contenido_borrado_en = now(), actualizado_en = now()
                FROM vencidos v
                WHERE a.id = v.id
                RETURNING a.id, a.storage_key
            )
            SELECT m.id, m.storage_key
            FROM archivos_marcados m
        $funcion$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCION} TO chullpi_app")

    # El rechazo de un especialista borra fragmentos sin conceder SELECT.
    op.execute(
        """
        CREATE POLICY fragmento_revisor_delete ON fragmento_privado
        FOR DELETE USING (
            empresa_id = ANY (
                string_to_array(
                    current_setting('app.empresa_ids', true), ','
                )::uuid[]
            )
            AND current_setting('app.rol', true)
                IN ('revisor', 'admin', 'superadmin')
            AND EXISTS (
                SELECT 1
                FROM archivo_subido a
                WHERE a.id = fragmento_privado.upload_id
                  AND a.empresa_id = fragmento_privado.empresa_id
                  AND a.rol_origen = 'especialista'
            )
        )
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS fragmento_revisor_delete ON fragmento_privado"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCION} FROM chullpi_app")
    op.execute("DROP FUNCTION IF EXISTS public.caducar_archivos_privados()")
