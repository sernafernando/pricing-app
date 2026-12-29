"""What is chosen in a venta por fuera goes to Odoo by itself, one by one, with the full loads turned off (owner, 28/12:
«si lo selecciono debería pasarlo automático a odoo si no se pasó, sino como lo usamos?»).

Choosing only writes here: the customer's record (`odoo_clientes`, `pendiente`), which the sale points at, and the
product's row (`odoo_productos`, `pendiente`). The `odoo.on_choice` worker sends them with the same code and rules as the
loads (`clientes_carga.send_waiting`, `productos.pasar_pendientes`), and tries again by itself until they are in.

`SWITCH`, off until the owner turns it on (`scripts/odoo_pasar_al_elegir`): with it off everything can be chosen and
saved, nothing is written in Odoo, and what waits goes when it is turned on. Only invoicing needs them there.
The trial products also wait for a switch of their own (`trial_products.goes_to_odoo`)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.configuracion import Configuracion
from app.models.odoo_cliente import ODOO_PENDIENTE, OdooCliente
from app.models.odoo_producto import PENDIENTE, OdooProducto
from app.services.odoo import clientes, clientes_carga, own_key, productos
from app.services.trial_products import goes_to_odoo, is_trial

SWITCH = "odoo.on_choice"
ON = "activa"

_NOT_YET = "Todavía no está en Odoo"
_ALONE = "Se vuelve a intentar solo."
PASSING = "Pasando a Odoo…"
OFF = f"{_NOT_YET}: el pase a Odoo está apagado. Cuando se encienda, pasa solo."
TRIAL_OFF = f"{_NOT_YET}: los productos de prueba no se pasan a Odoo por ahora."
NOT_ASKED = f"{_NOT_YET}: pasa al guardar la venta."
NOT_CONFIGURED = f"{_NOT_YET}: Odoo no está configurado."
_NO_ANSWER = f"{_NOT_YET}: Odoo no contesta. {_ALONE}"
_NOT_ACCEPTED = f"{_NOT_YET}: Odoo no lo aceptó. {_ALONE}"
# By the stored reason; an error of Odoo is stored as its type and operation.
_REASONS = {
    own_key.WithoutKey.__name__: f"{_NOT_YET}: quien lo creó no tiene clave de Odoo. Pasa solo cuando guarde una venta con este cliente alguien que la tenga y pueda crear clientes.",
    clientes_carga.HELD: f"{_NOT_YET}: ya hay un contacto con su documento y alguien los tiene que vincular.",
    productos.SIN_NOMBRE: f"{_NOT_YET}: el producto no tiene nombre. {_ALONE}",
    productos.SIN_IVA: f"{_NOT_YET}: el producto no tiene IVA en GBP. {_ALONE}",
    productos.VARIOS_IVA: f"{_NOT_YET}: el producto tiene más de un IVA en GBP. {_ALONE}",
    productos.IVA_CERO: f"{_NOT_YET}: el producto tiene IVA cero en GBP. {_ALONE}",
    productos.IVA_NO_ESTA_EN_ODOO: f"{_NOT_YET}: Odoo no tiene su IVA. {_ALONE}",
    productos.NO_SE_VENDE: f"{_NOT_YET}: su categoría en GBP no es para la venta.",
}


@dataclass(frozen=True)
class Notice:
    """What the screen says of one that is not in Odoo. `delayed`: it is not a matter of seconds."""

    text: str
    delayed: bool


def is_on(db: Session) -> bool:
    return db.scalar(select(Configuracion.valor).where(Configuracion.clave == SWITCH)) == ON


def ask_customer(db: Session, cust_id: int) -> bool:
    """Leave the customer waiting for Odoo, unless it is there or waiting already. One that failed is tried again now,
    if the switch is on. False when it cannot wait: it does not exist, is our own company, or is still being created.
    Does not commit."""
    if db.scalar(select(OdooCliente.pricing_cust_id).where(OdooCliente.pricing_cust_id == cust_id)) is None:
        return clientes_carga.add_waiting(db, cust_id)
    if not is_on(db):
        return True
    db.execute(
        update(OdooCliente)
        .where(
            OdooCliente.pricing_cust_id == cust_id,
            OdooCliente.odoo_estado == ODOO_PENDIENTE,
            OdooCliente.odoo_intentos > 0,
        )
        .values(odoo_intentos=0, odoo_proximo_intento_el=func.now())
        .execution_options(synchronize_session=False)
    )
    return True


def ask_products(db: Session, item_ids: Iterable[int]) -> None:
    """The same for these products, which exist. Does not commit."""
    ids = sorted(set(item_ids))  # sorted: two sales with the same products lock them in the same order
    if not ids:
        return
    db.execute(
        insert(OdooProducto)
        .values([{"pricing_item_id": i, "gbp_item_id": None if is_trial(i) else i, "estado": PENDIENTE} for i in ids])
        .on_conflict_do_nothing()
    )
    db.execute(
        update(OdooProducto)
        .where(
            OdooProducto.pricing_item_id.in_(ids),
            OdooProducto.odoo_product_id.is_(None),
            OdooProducto.intentos > 0,
        )
        .values(intentos=0, ultimo_intento_el=None)
        .execution_options(synchronize_session=False)
    )


def customer_notice(db: Session, cust_id: int) -> Optional[Notice]:
    """What to say of this customer, or None when it is in Odoo."""
    row = db.execute(
        select(OdooCliente.odoo_partner_id, OdooCliente.odoo_ultimo_error, OdooCliente.origen).where(
            OdooCliente.pricing_cust_id == cust_id
        )
    ).first()
    if row is not None and row.odoo_partner_id is not None:
        return None
    if row is not None and row.origen == "alta" and clientes.configurado():
        # Created from Pricing: it goes by its own queue, which has no switch and gives up after some tries.
        notice = _notice(row.odoo_ultimo_error)
        return Notice(notice.text.removesuffix(f" {_ALONE}"), notice.delayed)
    return _general(db) or (Notice(NOT_ASKED, True) if row is None else _notice(row.odoo_ultimo_error))


def product_notices(db: Session, item_ids: Iterable[int]) -> dict[int, Notice]:
    """What to say of each of these products that is not in Odoo."""
    ids = set(item_ids)
    rows = {
        row.pricing_item_id: row
        for row in db.execute(
            select(OdooProducto.pricing_item_id, OdooProducto.odoo_product_id, OdooProducto.ultimo_error).where(
                OdooProducto.pricing_item_id.in_(ids)
            )
        )
    }
    missing = [i for i in ids if i not in rows or rows[i].odoo_product_id is None]
    held = {} if goes_to_odoo(db) else {i: Notice(TRIAL_OFF, True) for i in missing if is_trial(i)}
    general = _general(db) if missing else None
    return {
        i: held.get(i) or general or (_notice(rows[i].ultimo_error) if i in rows else Notice(NOT_ASKED, True))
        for i in missing
    }


def _general(db: Session) -> Optional[Notice]:
    """What holds all of them."""
    if not is_on(db):
        return Notice(OFF, True)
    return None if clientes.configurado() else Notice(NOT_CONFIGURED, True)


def _notice(error: Optional[str]) -> Notice:
    if error is None:
        return Notice(PASSING, False)
    if error.startswith("OdooNoResponde"):
        return Notice(_NO_ANSWER, True)
    return Notice(_REASONS.get(error, _NOT_ACCEPTED), True)
