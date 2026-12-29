"""The trial products (`models/trial_product`): which ones they are, who may use them and where they are read from.

`is_trial` is the only rule that tells them from the real ones: nobody looks at the code or the name.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.configuracion import Configuracion
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.models.usuario import Usuario
from app.services.permisos_service import PermisosService

PERMISSION = "ventas_fuera.use_trial_products"
# They are written in Odoo, by any of its loads, only with this on: a product has no undo there, and the periodic load is
# on in production. The owner decides it (`scripts/odoo_trial_products`).
ODOO_SWITCH = "odoo.trial_products"
ODOO_ON = "activa"
NOT_INVOICED = "Es un producto de prueba: no se puede facturar de verdad"


def is_trial(item_id: int) -> bool:
    return item_id >= FIRST_TRIAL_ITEM


def is_mixed(item_ids: Iterable[int]) -> bool:
    """A sale has only trial products or none."""
    return len({is_trial(i) for i in item_ids}) > 1


def goes_to_odoo(db: Session) -> bool:
    return db.scalar(select(Configuracion.valor).where(Configuracion.clave == ODOO_SWITCH)) == ODOO_ON


def may_use(db: Session, user: Usuario) -> bool:
    return PermisosService(db).tiene_permiso(user, PERMISSION)


def search(db: Session, query: str, limit: int) -> list[TrialProduct]:
    """The active ones with every word in the code or the name, or with that EAN; an exact code first."""
    words = query.split()
    if not words:
        return []
    named = and_(
        *(
            or_(TrialProduct.code.icontains(w, autoescape=True), TrialProduct.name.icontains(w, autoescape=True))
            for w in words
        )
    )
    exact = func.lower(TrialProduct.code) == query.strip().lower()
    return list(
        db.scalars(
            select(TrialProduct)
            .where(TrialProduct.active.is_(True), or_(TrialProduct.ean == query.strip(), named))
            .order_by(exact.desc(), TrialProduct.item_id)
            .limit(limit)
        )
    )


def names(db: Session, item_ids: Iterable[int]) -> dict[int, tuple[str, str]]:
    """The EAN and the name of the trial ones among those, as GBP gives them for a real product."""
    return {i: (p.ean, p.name) for i, p in read(db, item_ids).items()}


def by_ean(db: Session, eans: Iterable[str]) -> dict[str, tuple[int, str]]:
    """The trial products with those EANs: which one and its name."""
    rows = db.scalars(select(TrialProduct).where(TrialProduct.ean.in_(set(eans))))
    return {p.ean: (p.item_id, p.name) for p in rows}


def read(db: Session, item_ids: Iterable[int]) -> dict[int, TrialProduct]:
    """By id, the inactive ones too. Asks nothing when none of them is a trial one."""
    wanted = {i for i in item_ids if is_trial(i)}
    if not wanted:
        return {}
    return {p.item_id: p for p in db.scalars(select(TrialProduct).where(TrialProduct.item_id.in_(wanted)))}
