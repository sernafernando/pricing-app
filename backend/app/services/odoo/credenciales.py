"""Each Pricing user's own Odoo key: store it encrypted, use it only for that user, never show it (study §3).

- `guardar_credencial` encrypts and stores a key the bridge just issued (`pricing_issue_key`, PR O1); `revocar_credencial`
  erases it. Neither returns the key, and nothing here logs it.
- `estado_credencial` is the only view of a credential: has a key, expires on, revoked on. No key material.
- `ejecutar(db, usuario, ...)` is the only way to act in Odoo. The identity comes from `usuario`, the session's user, and
  nothing else: there is no parameter to name another user, so a request cannot act as someone else. The key is
  decrypted right before the call and not kept.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.core.secretos import cifrador_odoo
from app.models.odoo_credencial import OdooCredencial
from app.models.usuario import Usuario
from app.services.odoo.rpc import Identidad, cliente
from app.services.permisos_service import verificar_permiso

PERMISO_USAR = "odoo.calendario_tareas"
PERMISO_GESTIONAR = "usuarios.gestionar_odoo"
VERSION_CIFRADO = 1


class SinPermisoOdoo(PermissionError):
    """The user lacks `odoo.calendario_tareas`."""


class SinCredencialOdoo(LookupError):
    """The user has no usable Odoo key (none, revoked or expired)."""


@dataclass(frozen=True)
class EstadoCredencial:
    """What anyone may see of a credential: never the key."""

    tiene_clave: bool
    odoo_user_id: Optional[int]
    vence_el: Optional[datetime]
    revocada_el: Optional[datetime]


def guardar_credencial(db: Session, usuario_id: int, odoo_user_id: int, key: str, vence_el: Optional[datetime]) -> None:
    """Store (or replace) the user's Odoo key, encrypted. Flushes; the caller commits."""
    cifrada = cifrador_odoo().cifrar(key)
    fila = db.get(OdooCredencial, usuario_id)
    if fila is None:
        fila = OdooCredencial(usuario_id=usuario_id)
        db.add(fila)
    fila.odoo_user_id = odoo_user_id
    fila.key_cifrada = cifrada
    fila.emitida_el = datetime.now(timezone.utc)
    fila.vence_el = vence_el
    fila.revocada_el = None
    fila.version_cifrado = VERSION_CIFRADO
    db.flush()


def revocar_credencial(db: Session, usuario_id: int) -> bool:
    """Erase the stored key and mark it revoked. False when the user had none. Flushes; the caller commits."""
    fila = db.get(OdooCredencial, usuario_id)
    if fila is None or fila.key_cifrada is None:
        return False
    fila.key_cifrada = None
    fila.revocada_el = datetime.now(timezone.utc)
    db.flush()
    return True


def estado_credencial(db: Session, usuario_id: int) -> EstadoCredencial:
    fila = db.get(OdooCredencial, usuario_id)
    if fila is None:
        return EstadoCredencial(False, None, None, None)
    return EstadoCredencial(fila.key_cifrada is not None, fila.odoo_user_id, fila.vence_el, fila.revocada_el)


def _identidad(db: Session, usuario: Usuario) -> Identidad:
    """The session user's own Odoo identity, or refused."""
    if not verificar_permiso(db, usuario, PERMISO_USAR):
        raise SinPermisoOdoo(PERMISO_USAR)
    fila = db.get(OdooCredencial, usuario.id)
    if fila is None or fila.key_cifrada is None:
        raise SinCredencialOdoo("no Odoo key")
    vence = fila.vence_el
    if vence is not None:
        vence = vence if vence.tzinfo else vence.replace(tzinfo=timezone.utc)
        if vence <= datetime.now(timezone.utc):
            raise SinCredencialOdoo("Odoo key expired")
    return Identidad(fila.odoo_user_id, cifrador_odoo().descifrar(fila.key_cifrada))


def ejecutar(
    db: Session,
    usuario: Usuario,
    model: str,
    method: str,
    args: Sequence[Any] = (),
    kwargs: Optional[dict] = None,
) -> Any:
    """`model.method(*args, **kwargs)` in Odoo AS `usuario` (the session's user), with his own key."""
    return cliente().execute_kw(_identidad(db, usuario), model, method, args, kwargs)
