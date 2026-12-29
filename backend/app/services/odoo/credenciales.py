"""Each Pricing user's own Odoo key: store it encrypted, use it only for that user, never show it (study §3).

- `guardar_credencial` encrypts and stores a key the bridge just issued (`pricing_issue_key`, PR O1); `revocar_credencial`
  erases it. Neither returns the key, and nothing here logs it.
- `estado_credencial` is the only view of a credential: has a key, expires on, revoked on. No key material.
- `ejecutar(db, usuario, ...)` is the only way to act in Odoo. The identity comes from `usuario`, the session's user, and
  nothing else: there is no parameter to name another user, so a request cannot act as someone else. The key is
  decrypted right before the call and not kept.
- `identidad_de` is only for `own_key`: what a person asked for is sent by a worker afterwards, still as that person.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.core.secretos import SecretoIlegible, SecretosNoConfigurados, cifrador_odoo
from app.models.odoo_credencial import OdooCredencial
from app.models.usuario import Usuario
from app.services.odoo.rpc import Identidad, OdooCredencialesInvalidas, OdooError, OdooNoConfigurado, cliente
from app.services.permisos_service import verificar_permiso

logger = logging.getLogger(__name__)

PERMISO_USAR = "odoo.calendario_tareas"
PERMISO_GESTIONAR = "usuarios.gestionar_odoo"
VERSION_CIFRADO = 1


class OdooSinAcceso(PermissionError):
    """The session user may not act in Odoo: no permission, or no usable key (study §8.1)."""


class SinPermisoOdoo(OdooSinAcceso):
    """The user lacks `odoo.calendario_tareas`."""


class SinCredencialOdoo(OdooSinAcceso):
    """The user has no usable Odoo key (none, revoked or expired)."""


class TwinDeOtroUsuario(ValueError):
    """The Odoo user is the live twin of another Pricing user: one Odoo user never acts for two people."""


def _vencida(vence: Optional[datetime]) -> bool:
    if vence is None:
        return False
    vence = vence if vence.tzinfo else vence.replace(tzinfo=timezone.utc)
    return vence <= datetime.now(timezone.utc)


@dataclass(frozen=True)
class EstadoCredencial:
    """What anyone may see of a credential: never the key. `tiene_clave` is True for an expired key too; `usable`
    says whether it can act now (stored and not expired)."""

    tiene_clave: bool
    odoo_user_id: Optional[int]
    vence_el: Optional[datetime]
    revocada_el: Optional[datetime]

    @property
    def usable(self) -> bool:
        return self.tiene_clave and not _vencida(self.vence_el)


def verificar_twin_libre(db: Session, odoo_user_id: int, usuario_id: int) -> Optional[OdooCredencial]:
    """Another Pricing user's credential row for this Odoo user, or None. If that row is live (a key stored), the
    twin is not free: `TwinDeOtroUsuario`. Call it before minting a key, so no key is issued for a taken twin."""
    previa = (
        db.query(OdooCredencial)
        .filter(OdooCredencial.odoo_user_id == odoo_user_id, OdooCredencial.usuario_id != usuario_id)
        .one_or_none()
    )
    if previa is not None and previa.key_cifrada is not None:
        raise TwinDeOtroUsuario(f"Odoo user {odoo_user_id} is the twin of usuario {previa.usuario_id}")
    return previa


def guardar_credencial(
    db: Session,
    usuario_id: int,
    odoo_user_id: int,
    key: str,
    vence_el: Optional[datetime],
    odoo_partner_id: Optional[int] = None,
) -> None:
    """Store (or replace) the user's Odoo key, encrypted. Flushes; the caller commits.

    The Odoo user may have been another Pricing user's twin: if that credential is revoked (no key) its row is dropped
    so the twin moves here; if it is live, `TwinDeOtroUsuario`. A new twin without `odoo_partner_id` clears the old
    twin's partner, so nobody keeps inviting it; the same twin re-keyed keeps its partner."""
    cifrada = cifrador_odoo().cifrar(key)
    previa = verificar_twin_libre(db, odoo_user_id, usuario_id)
    if previa is not None:
        db.delete(previa)
        db.flush()
    fila = db.get(OdooCredencial, usuario_id)
    if fila is None:
        fila = OdooCredencial(usuario_id=usuario_id)
        db.add(fila)
    if odoo_partner_id is not None or fila.odoo_user_id != odoo_user_id:
        fila.odoo_partner_id = odoo_partner_id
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


def identidad_de(db: Session, usuario: Usuario) -> Identidad:
    """This user's own Odoo identity, or refused."""
    if not verificar_permiso(db, usuario, PERMISO_USAR):
        raise SinPermisoOdoo(PERMISO_USAR)
    fila = db.get(OdooCredencial, usuario.id)
    if fila is None or fila.key_cifrada is None:
        raise SinCredencialOdoo("no Odoo key")
    if _vencida(fila.vence_el):
        raise SinCredencialOdoo("Odoo key expired")
    try:
        key = cifrador_odoo().descifrar(fila.key_cifrada)
    except SecretoIlegible:
        # e.g. the Fernet key that encrypted it was dropped: as good as no key (the sync re-issues it).
        key = None
    if key is None:
        raise SinCredencialOdoo("Odoo key unreadable")
    return Identidad(fila.odoo_user_id, key)


def ejecutar(
    db: Session,
    usuario: Usuario,
    model: str,
    method: str,
    args: Sequence[Any] = (),
    kwargs: Optional[dict] = None,
    timeout: Optional[float] = None,
) -> Any:
    """`model.method(*args, **kwargs)` in Odoo AS `usuario` (the session's user), with his own key."""
    return cliente().execute_kw(identidad_de(db, usuario), model, method, args, kwargs, timeout=timeout)


def renovar_clave(db: Session, usuario: Usuario) -> bool:
    """After Odoo refused this user's key: issue another one now. Whether it was done. Commits: call it with nothing
    of the caller's pending in `db`."""
    return OdooCliente(db, usuario, 0, None)._reemitir_clave()


class OdooCliente:
    """The session user's handle on Odoo (study §8.1). Holds no key: each `call` decrypts it for that call only."""

    def __init__(self, db: Session, usuario: Usuario, uid: int, partner_id: Optional[int]) -> None:
        self._db = db
        self._usuario = usuario
        self.uid = uid
        self.partner_id = partner_id

    def call(self, model: str, method: str, *args: Any, **kwargs: Any) -> Any:
        """`execute_kw(model, method, args, kwargs)` as this user; raises the typed errors of `rpc`.

        When Odoo refuses the key (study §4 "Odoo answers invalid credentials"), the key is re-issued ONCE and the
        call retried once with the new one; a second refusal, or a failed re-issue, raises the refusal.
        """
        rechazo: Optional[OdooCredencialesInvalidas] = None
        try:
            return ejecutar(self._db, self._usuario, model, method, args, kwargs)
        except OdooCredencialesInvalidas as exc:
            rechazo = exc
        if not self._reemitir_clave():
            raise rechazo
        return ejecutar(self._db, self._usuario, model, method, args, kwargs)

    def _reemitir_clave(self) -> bool:
        """Re-issue this user's key now and commit it (the old one is already dead in Odoo). On failure the user is
        queued for the worker, which retries with backoff and warns the admins when it gives up."""
        from app.services.odoo import sync  # lazy: sync imports this module

        fallo: Optional[str] = None
        resultado = ""
        try:
            with self._db.begin_nested():
                resultado = sync.sincronizar_usuario(
                    self._db, self._usuario.id, forzar_clave=True, actor_id=self._usuario.id
                )
        except (OdooError, OdooNoConfigurado, SecretosNoConfigurados, TwinDeOtroUsuario) as exc:
            fallo = type(exc).__name__
        if fallo is None and resultado != "clave_emitida":
            # e.g. the user was disabled meanwhile (the twin is gone now): no new key, so no retry
            self._db.commit()
            return False
        if fallo is not None:
            logger.warning("odoo key re-issue failed for usuario_id=%s: %s", self._usuario.id, fallo)
            sync.encolar(self._db, [self._usuario.id])
            self._db.commit()
            return False
        self._db.commit()
        fila = self._db.get(OdooCredencial, self._usuario.id)
        if fila is not None:
            self.uid, self.partner_id = fila.odoo_user_id, fila.odoo_partner_id
        return True

    def __repr__(self) -> str:
        return f"OdooCliente(usuario_id={self._usuario.id}, uid={self.uid})"


def cliente_para(db: Session, usuario: Usuario) -> OdooCliente:
    """The session user's Odoo client, or `OdooSinAcceso` (no permission, or no usable key)."""
    identidad_de(db, usuario)  # refuses now rather than on the first call
    fila = db.get(OdooCredencial, usuario.id)
    return OdooCliente(db, usuario, fila.odoo_user_id, fila.odoo_partner_id)


def partners_de(db: Session, usuario_ids: Sequence[int]) -> dict[int, int]:
    """Pricing `usuario_id` -> twin `res.partner` id, for the users that have a live twin (to invite or assign them)."""
    if not usuario_ids:
        return {}
    filas = (
        db.query(OdooCredencial.usuario_id, OdooCredencial.odoo_partner_id)
        .filter(
            OdooCredencial.usuario_id.in_(list(usuario_ids)),
            OdooCredencial.odoo_partner_id.isnot(None),
            OdooCredencial.revocada_el.is_(None),
        )
        .all()
    )
    return {usuario_id: partner_id for usuario_id, partner_id in filas}


def personas_invitables(db: Session, excluir_id: int) -> list[tuple[int, str]]:
    """`(usuario_id, nombre)` of the active Pricing users with a live twin, by name: the people `partners_de` resolves,
    so the ones an event may invite or a team view may show. `excluir_id` (the person asking) is left out."""
    filas = (
        db.query(Usuario.id, Usuario.nombre)
        .join(OdooCredencial, OdooCredencial.usuario_id == Usuario.id)
        .filter(
            Usuario.activo.is_(True),
            Usuario.id != excluir_id,
            OdooCredencial.odoo_partner_id.isnot(None),
            OdooCredencial.revocada_el.is_(None),
        )
        .order_by(Usuario.nombre, Usuario.id)
        .all()
    )
    return [(usuario_id, nombre) for usuario_id, nombre in filas]


def usuarios_de_partners(db: Session, partner_ids: Sequence[int]) -> dict[int, int]:
    """The reverse map: twin `res.partner` id -> Pricing `usuario_id` (to show attendees as Pricing users). Like
    `partners_de`, only live (not revoked) twins: a revoked twin is shown with Odoo's name, not as a Pricing user."""
    if not partner_ids:
        return {}
    filas = (
        db.query(OdooCredencial.odoo_partner_id, OdooCredencial.usuario_id)
        .filter(OdooCredencial.odoo_partner_id.in_(list(partner_ids)), OdooCredencial.revocada_el.is_(None))
        .all()
    )
    return {partner_id: usuario_id for partner_id, usuario_id in filas}


def uids_de(db: Session, usuario_ids: Sequence[int]) -> dict[int, int]:
    """Pricing `usuario_id` -> twin `res.users` id, for the users that have a live twin (to assign them tasks)."""
    if not usuario_ids:
        return {}
    filas = (
        db.query(OdooCredencial.usuario_id, OdooCredencial.odoo_user_id)
        .filter(
            OdooCredencial.usuario_id.in_(list(usuario_ids)),
            OdooCredencial.odoo_user_id.isnot(None),
            OdooCredencial.revocada_el.is_(None),
        )
        .all()
    )
    return {usuario_id: uid for usuario_id, uid in filas}


def usuarios_de_uids(db: Session, uids: Sequence[int]) -> dict[int, int]:
    """The reverse map: twin `res.users` id -> Pricing `usuario_id` (to show assignees as Pricing users). Like
    `uids_de` and `usuarios_de_partners`, only live (not revoked) twins: a revoked twin is shown with Odoo's name."""
    if not uids:
        return {}
    filas = (
        db.query(OdooCredencial.odoo_user_id, OdooCredencial.usuario_id)
        .filter(OdooCredencial.odoo_user_id.in_(list(uids)), OdooCredencial.revocada_el.is_(None))
        .all()
    )
    return {uid: usuario_id for uid, usuario_id in filas}
