"""What a person asks for in a sale goes to Odoo with their own key (owner, 09/12; odoo-roadmap N): invoices, credit
notes and new customers. The Pricing system operator is left for what nobody asked for.

Off until `ODOO_SALES_OWN_KEYS_ON`: everything goes with the system operator, as it did. On, nothing falls back on it: what
has nobody with a key waits.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Optional, TypeVar

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.usuario import Usuario
from app.services.odoo.credenciales import OdooSinAcceso, identidad_de, renovar_clave
from app.services.odoo.rpc import Identidad, OdooCredencialesInvalidas
from app.services.supplier_order_odoo import NO_KEY

LOST = "Quien lo pidió no tiene una clave de Odoo activa"
REFUSED = "Odoo rechazó la clave de quien lo pidió y no se pudo renovar"

T = TypeVar("T")


class WithoutKey(OdooSinAcceso):
    """There is no key to do it with, and nothing was sent to Odoo with another one. The message is for the person."""


class KeyRefused(WithoutKey):
    """There is one, but Odoo refuses it and it could not be renewed."""


def is_on() -> bool:
    return settings.ODOO_SALES_OWN_KEYS_ON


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


def has_key(db: Session, user: Usuario) -> bool:
    try:
        _identity(db, user, LOST)
    except WithoutKey:
        return False
    return True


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
                raise KeyRefused(REFUSED) from error
            identity = _identity(db, user, LOST)
    return do(identity)
