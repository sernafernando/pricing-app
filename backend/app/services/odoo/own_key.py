"""What a person asks for in a sale goes to Odoo with their own key (owner, 09/12; odoo-roadmap N): invoices, credit
notes and new customers. The Pricing system operator is left for what nobody asked for.

Off until `ODOO_SALES_OWN_KEYS_ON`: everything goes with the system operator, as it did. On, nothing a person did falls
back on it: without a key they are refused before anything is written, and what was already asked for waits.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Optional, TypeVar

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.secretos import SecretosNoConfigurados
from app.models.usuario import Usuario
from app.services.odoo.credenciales import OdooSinAcceso, SinPermisoOdoo, identidad_de, renovar_clave
from app.services.odoo.rpc import Identidad, OdooCredencialesInvalidas
from app.services.supplier_order_odoo import NO_KEY

LOST = "Quien lo pidió no tiene una clave de Odoo activa"
REFUSED = "Odoo rechazó la clave de quien lo pidió y no se pudo renovar"

T = TypeVar("T")


_PROBLEMS = {
    "no_key": "Ahora no tenés una activa.",
    "no_permission": ("La da el permiso Calendario y tareas de Odoo, que no tenés: pedíselo a un administrador."),
    "not_configured": "La conexión con Odoo no está configurada: avisale a un administrador.",
}


class WithoutKey(OdooSinAcceso):
    """There is no key to do it with, and nothing was sent to Odoo with another one. The message is for the person."""


class Refused(WithoutKey):
    """Refused before saving anything, and why (`problem`). The routes answer `body` with `status`
    (`exceptions.own_key_refused_handler`)."""

    def __init__(self, problem: str, message: str) -> None:
        super().__init__(message)
        self.problem = problem
        self.status = 503 if problem == "not_configured" else 403

    def body(self) -> dict[str, str]:
        return {"codigo": "sin_clave_odoo", "detail": str(self), "problem": self.problem}


def is_on() -> bool:
    return settings.ODOO_SALES_OWN_KEYS_ON


def edits_on() -> bool:
    """Whether the changes of a customer go that way too (`customer_edits`)."""
    return is_on() and settings.ODOO_CUSTOMER_EDITS_OWN_KEYS_ON


def require(db: Session, user: Usuario) -> None:
    """Before writing anything down: refused if this person could not do it in Odoo."""
    if is_on():
        _identity(db, user, NO_KEY)


def _identity(db: Session, user: Optional[Usuario], message: str) -> Identidad:
    if user is None or not user.activo:
        raise WithoutKey(message)
    try:
        return identidad_de(db, user)
    except OdooSinAcceso as error:
        raise WithoutKey(message) from error


def problem(db: Session, user: Usuario) -> Optional[str]:
    """Why this person cannot act in Odoo with their own key now: `no_permission` (the one that gives the key), `no_key`
    (none, revoked or expired) or `not_configured`. None when they can, or while this is off."""
    if not is_on():
        return None
    try:
        identidad_de(db, user)
    except SecretosNoConfigurados:
        return "not_configured"
    except SinPermisoOdoo:
        return "no_permission"
    except OdooSinAcceso:
        return "no_key"
    return None


def refusal(db: Session, user: Usuario, needs: str) -> Optional[Refused]:
    """Why this person cannot do it, as they read it after `needs` (what it takes a key for), or None."""
    found = problem(db, user)
    return Refused(found, f"{needs} {_PROBLEMS[found]}") if found else None


def act(
    session: Callable[[], AbstractContextManager[Session]],
    user_id: Optional[int],
    do: Callable[[Optional[Identidad]], T],
) -> T:
    """`do` with this person's key, or with None (the system operator) while this is off. No session is open meanwhile.
    A key that Odoo refuses is renewed once and `do` is repeated, so it has to be safe to repeat."""
    if not is_on():
        return do(None)
    with session() as db:
        identity = _identity(db, db.get(Usuario, user_id) if user_id else None, LOST)
    try:
        return do(identity)
    except OdooCredencialesInvalidas as error:
        with session() as db:
            user = db.get_one(Usuario, user_id)
            if not renovar_clave(db, user):
                raise WithoutKey(REFUSED) from error
            identity = _identity(db, user, LOST)
    return do(identity)
