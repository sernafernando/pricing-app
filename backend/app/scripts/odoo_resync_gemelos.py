"""One-off: re-sync the Odoo twins of everyone who must have one, after a permission was granted outside the hooks.

The permission and role screens enqueue the twins they change. A migration that seeds a permission of
`sync.PERMISOS_DEL_GEMELO` to a role (as `20270137_odoo_proyectos_permiso` gave `odoo.proyectos` to ADMIN) does not, so
those twins keep their old Odoo groups ("No tenés permiso en Odoo para eso.") until the worker starts again or the
nightly reconcile, that compare the groups. Run this to do it now, for everybody:

    python -m app.scripts.odoo_resync_gemelos

It only enqueues (`odoo_sync_pendientes`); the `odoo_sync_usuario` worker sets each twin's groups from the person's
current permissions, the same as a grant from the screen. Safe to repeat. Prints the enqueued ids, never a key.
"""

from __future__ import annotations

from app.core.database import SessionLocal
from app.services.odoo import sync


def main() -> int:
    db = SessionLocal()
    try:
        ids = sync.encolar_titulares(db)
        db.commit()
    finally:
        db.close()
    print(f"Encolados para sincronizar con Odoo: {len(ids)} {ids}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
