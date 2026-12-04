"""Test helper: let a user open a ticket under the per-ticket visibility rule (`_check_acceso_ticket`, the same rule as
the list): `tickets.ver` plus an active membership in the ticket's sector. For tests about something else (triage,
workflows); the rule itself is pinned in `test_ticket_acceso_scope.py`."""

from app.models.permiso import Permiso, UsuarioPermisoOverride
from app.tickets.models.sector_usuario import SectorUsuario


def ver_ticket(db, usuario, ticket) -> None:
    permiso = db.query(Permiso).filter(Permiso.codigo == "tickets.ver").first()
    if permiso is None:
        permiso = Permiso(codigo="tickets.ver", nombre="tickets.ver", categoria="tickets")
        db.add(permiso)
        db.flush()
    ya = (
        db.query(UsuarioPermisoOverride)
        .filter(UsuarioPermisoOverride.usuario_id == usuario.id, UsuarioPermisoOverride.permiso_id == permiso.id)
        .first()
    )
    if ya is None:
        db.add(UsuarioPermisoOverride(usuario_id=usuario.id, permiso_id=permiso.id, concedido=True))
    db.add(SectorUsuario(sector_id=ticket.sector_id, usuario_id=usuario.id, activo=True))
    db.flush()
