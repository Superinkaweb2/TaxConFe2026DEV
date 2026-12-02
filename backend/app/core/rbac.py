"""Modelos de usuario actual y control por roles."""

from uuid import UUID

from pydantic import BaseModel

ROL_ADMIN = "admin"
ROL_ESPECIALISTA = "especialista"
ROL_REVISOR = "revisor"
ROL_CLIENTE = "cliente"

ROLES_APROBACION = (ROL_REVISOR, ROL_ADMIN)


class Membership(BaseModel):
    empresa_id: UUID
    rol: str


class CurrentUser(BaseModel):
    id: UUID
    email: str
    nombre: str
    es_admin_ff: bool
    mfa_activo: bool
    empresa_ids: list[UUID]
    memberships: list[Membership]

    def has_role(self, *roles: str) -> bool:
        """admin FF tiene rol administrativo; no sustituye checks de empresa."""
        if self.es_admin_ff:
            return True
        return any(m.rol in roles for m in self.memberships)

    def roles_for(self, empresa_id: UUID) -> set[str]:
        return {m.rol for m in self.memberships if m.empresa_id == empresa_id}
