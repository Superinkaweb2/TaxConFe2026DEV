"""Modelos de usuario actual y control por roles."""

from uuid import UUID

from pydantic import BaseModel

ROL_ADMIN = "admin"
ROL_ESPECIALISTA = "especialista"
ROL_REVISOR = "revisor"
ROL_CLIENTE = "cliente"
ROL_SUPERADMIN = "superadmin"

ROLES_APROBACION = (ROL_REVISOR, ROL_ADMIN, ROL_SUPERADMIN)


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
    es_superadmin: bool = False

    def has_role(self, *roles: str) -> bool:
        """Admin FF tiene permisos; superadmin añade gestión de administradores."""
        if self.es_admin_ff or self.es_superadmin:
            return True
        return any(m.rol in roles for m in self.memberships)

    def roles_for(self, empresa_id: UUID) -> set[str]:
        roles = {m.rol for m in self.memberships if m.empresa_id == empresa_id}
        if self.es_admin_ff or self.es_superadmin:
            roles.add(ROL_ADMIN)
        if self.es_superadmin:
            roles.add(ROL_SUPERADMIN)
        return roles

    def can_manage_admins(self) -> bool:
        return self.es_superadmin
