"""What a venta por fuera charges for its shipment (odoo-roadmap J): the line that goes in by itself with it.

- The line is an ordinary one, with the item 460, tied to its shipment. Its price comes from `services/shipping_prices`,
  with VAT, and is worked out again when the address, the transport, the size or the products change. A table that
  changes does not move the price of a loaded one.
- A person's price stays. The one of the table is offered next to it.
- Given for free (`waived`) it is worth 0, and keeps the price it had, who did it and when. It stays so until somebody
  charges it again.
- The first shipment of a sale is charged when it is loaded. Another one, only when somebody says so: correcting one that
  is not charged never charges it.
- Only a draft that is not invoiced changes: afterwards the shipment comes and goes, and the sale stays as it is.

The callers have the sale locked (`ventas_pedidos.tomar`), and commit. Who loads and corrects is `services/sale_shipments`;
the lines of the screen are checked in `services/ventas_fuera_pedidos`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.shipping_price import SaleShippingCharge
from app.models.usuario import Usuario
from app.models.venta_pedido import BORRADOR, VentaPedido, VentaPedidoLinea
from app.schemas.sale_shipments import ChargeIn, ChargeOut
from app.services import document_history, shipping_prices, ventas_pedidos
from app.services import ventas_fuera_precios as precios
from app.services.document_history import Change

# "Gastos de Envío". The other one, 2953, is Tienda Nube's.
ITEM = 460
CODE = str(ITEM)
NAME = "Gastos de envío"
VAT = Decimal("21.00")
_NET = Decimal("0.0000000001")  # `waived_price`


class PriceNeeded(ValueError):
    """Nobody knows what to charge: a person has to say it. The message is for them."""


@dataclass(frozen=True)
class Quote:
    """What the shipment is worth now, and what it came from."""

    zone: Optional[str]
    size: Optional[str]
    size_by_hand: bool
    price: Optional[Decimal]
    price_by_hand: bool
    waived: bool
    # Of the table for this zone and size.
    table_price: Optional[Decimal]
    # The zone or the size changed and there is no price for the new ones: the one it had stays.
    outdated: bool = False


def is_open(db: Session, sale: VentaPedido) -> bool:
    """Whether what it charges can still change."""
    return sale.estado == BORRADOR and not ventas_pedidos.en_vigor(db, sale.id)


def products_of(lines: Iterable[VentaPedidoLinea]) -> list[tuple[int, int]]:
    return [(line.item_id, int(line.cantidad)) for line in lines if line.item_id != ITEM]


def quote(
    db: Session,
    shipment: EtiquetaEnvio,
    charge: Optional[SaleShippingCharge],
    products: Sequence[tuple[int, int]],
    wanted: ChargeIn,
) -> Quote:
    """`charge` is what it had, None for a new one."""
    zone = shipping_prices.zone_of(db, shipment.manual_zip_code, shipment.transporte_id)
    size = wanted.size or shipping_prices.size_of(db, products)
    of_table = shipping_prices.price_of(db, zone, size)
    from_table = charge is not None and not charge.price_by_hand and charge.price is not None
    price, outdated = wanted.price, False
    if price is None and from_table and (zone, size) == (charge.zone, charge.size):
        price = of_table = charge.price
    elif price is None:
        price = of_table
        if price is None and from_table:
            zone, size, price, outdated = charge.zone, charge.size, charge.price, True
    return Quote(
        zone=zone,
        size=size,
        size_by_hand=wanted.size is not None,
        price=price,
        price_by_hand=wanted.price is not None,
        waived=wanted.waived,
        table_price=of_table,
        outdated=outdated,
    )


def as_it_is(charge: SaleShippingCharge) -> ChargeIn:
    """What was asked for the last time."""
    return ChargeIn(
        size=charge.size if charge.size_by_hand else None,
        price=charge.price if charge.price_by_hand else None,
        waived=charge.waived_at is not None,
    )


def price_line(quoted: Quote) -> precios.Linea:
    """For the arithmetic of the sale. The price of the whole order never changes it."""
    line = precios.Linea(nombre=NAME, cantidad=Decimal(1), iva=VAT, fijo=True)
    if quoted.waived:
        line.modo, line.valor = precios.SIN_IVA, Decimal(0)
    elif quoted.price is not None:
        line.modo, line.valor = precios.CON_IVA, quoted.price
    return line


def write(line: VentaPedidoLinea, charge: SaleShippingCharge, quoted: Quote, user_id: Optional[int]) -> None:
    """Leave the line and its charge as quoted. The line's `precio_neto` is the sale's: `reprice`, or who saves it."""
    priced = price_line(quoted)
    line.item_id, line.descripcion, line.cantidad, line.iva = ITEM, NAME, 1, VAT
    line.price_mode, line.price_entered, line.price_fixed = priced.modo, priced.valor, True
    line.shipment_id = charge.shipment_id
    known = quoted.waived and quoted.price is not None
    line.waived_price = (quoted.price / precios.factor(VAT)).quantize(_NET) if known else None
    charge.zone, charge.size, charge.size_by_hand = quoted.zone, quoted.size, quoted.size_by_hand
    charge.price, charge.price_by_hand = quoted.price, quoted.price_by_hand
    if not quoted.waived:
        charge.waived_at = charge.waived_by_id = None
    elif charge.waived_at is None:
        charge.waived_at, charge.waived_by_id = datetime.now(UTC), user_id


def reprice(sale: VentaPedido) -> None:
    """A line that comes or goes moves the cents that the others need for the invoice to total what was typed."""
    lines = list(sale.lineas)
    priced = [
        precios.Linea(
            nombre=line.descripcion,
            cantidad=line.cantidad,
            iva=line.iva,
            costo=line.unit_cost,
            modo=line.price_mode,
            valor=line.price_entered,
            fijo=line.price_fixed,
        )
        for line in lines
    ]
    precios.calcular(priced)
    for line, new in zip(lines, priced):
        if new.neto is not None:
            line.precio_neto = new.neto
    # What the open screens compare: the sale is another version.
    sale.actualizado_el = datetime.now(UTC)


# --- With its shipment -------------------------------------------------------------------------------------------


def put(
    db: Session,
    sale: VentaPedido,
    shipment: EtiquetaEnvio,
    wanted: Optional[ChargeIn],
    user_id: Optional[int],
    *,
    new: bool = False,
    back: bool = False,
) -> list[Change]:
    """The shipment was loaded or corrected. `wanted`: what the person asked for, None when they said nothing. What
    changed, for the history. One that is not charged enters by itself only when it is `new`, or when it goes again
    (`back`): with what it charged, whatever the table says now. Raises `PriceNeeded`."""
    if not is_open(db, sale):
        return []
    line = _line_of(sale, shipment.id)
    charge = db.get(SaleShippingCharge, shipment.id)
    if line is None and wanted is None:
        enters = new or (back and charge is not None)
        if not enters or any(ln.item_id == ITEM for ln in sale.lineas):
            return []
    if wanted is None:
        wanted = as_it_is(charge) if charge else ChargeIn()
    quoted = quote(db, shipment, charge, products_of(sale.lineas), wanted)
    if quoted.price is None and not quoted.waived:
        raise PriceNeeded(_missing(quoted))
    if quoted.outdated and not quoted.waived and not back:
        # The products made it so, and who saved them kept its price: it does not stop correcting something else.
        zone = shipping_prices.zone_of(db, shipment.manual_zip_code, shipment.transporte_id)
        if line is not None and zone == charge.zone and wanted == as_it_is(charge):
            return []
        raise PriceNeeded("No hay un precio de envío para la zona y el tamaño nuevos: escribí cuánto se le cobra.")
    before = describe(charge) if charge and line else None
    if charge is None:
        charge = SaleShippingCharge(shipment_id=shipment.id)
        db.add(charge)
    if line is None:
        line = VentaPedidoLinea(renglon=max((ln.renglon for ln in sale.lineas), default=0) + 1, precio_neto=Decimal(0))
        sale.lineas.append(line)
    write(line, charge, quoted, user_id)
    after = describe(charge)
    if before == after:
        return []
    reprice(sale)
    db.flush()
    return [Change(label="Se le cobra al cliente", before=before, after=after)]


def take_out(db: Session, sale: VentaPedido, shipment_ids: Iterable[int]) -> list[Change]:
    """Those shipments do not go any more. What they charged is kept, in case they come back."""
    gone = set(shipment_ids)
    lines = [line for line in sale.lineas if line.shipment_id in gone]
    if not lines or not is_open(db, sale):
        return []
    charges = {line.shipment_id: db.get(SaleShippingCharge, line.shipment_id) for line in lines}
    changes = [
        Change(label="Se le cobra al cliente", before=describe(charges[line.shipment_id]), after=None) for line in lines
    ]
    for line in lines:
        sale.lineas.remove(line)
    reprice(sale)
    db.flush()
    return changes


def bring_back(db: Session, sale: VentaPedido, shipment: EtiquetaEnvio) -> list[Change]:
    """It goes again: with what it charged, if it did and nothing else is charged in the meantime."""
    return put(db, sale, shipment, None, None, back=True)


def of_no_shipment(db: Session, sale: VentaPedido) -> list[VentaPedidoLinea]:
    """The lines whose shipment was cancelled or deleted while the sale could not change."""
    charged = [line for line in sale.lineas if line.item_id == ITEM]
    if not charged:
        return []
    going = set(
        db.scalars(
            select(EtiquetaEnvio.id).where(
                EtiquetaEnvio.id.in_([ln.shipment_id for ln in charged if ln.shipment_id]),
                EtiquetaEnvio.flag_envio.is_(None),
            )
        )
    )
    return [line for line in charged if line.shipment_id not in going]


def drop_the_gone(db: Session, sale: VentaPedido) -> None:
    """The sale was opened again to be corrected."""
    gone = of_no_shipment(db, sale)
    if not gone or not is_open(db, sale):
        return
    for line in gone:
        sale.lineas.remove(line)
    reprice(sale)
    db.flush()


def _line_of(sale: VentaPedido, shipment_id: int) -> Optional[VentaPedidoLinea]:
    return next((line for line in sale.lineas if line.shipment_id == shipment_id), None)


def _missing(quoted: Quote) -> str:
    if quoted.zone is None:
        why = "ese código postal no tiene zona"
    elif quoted.size is None:
        why = "falta la medida de un producto: elegí el tamaño"
    else:
        why = f"no hay un precio cargado para {quoted.zone}, {quoted.size}"
    return f"Falta cuánto se le cobra por el envío ({why}). Escribí el precio o bonificalo."


# --- As it is shown ----------------------------------------------------------------------------------------------


def describe(charge: SaleShippingCharge) -> str:
    amount = None if charge.price is None else document_history.money(charge.price)
    if charge.waived_at is not None:
        return f"Bonificado (eran {amount})" if amount else "Bonificado"
    return f"{amount} con IVA"


def shown(db: Session, shipment_ids: Iterable[int]) -> dict[int, ChargeOut]:
    """By shipment, whether or not it has its line in the sale."""
    charges = db.scalars(select(SaleShippingCharge).where(SaleShippingCharge.shipment_id.in_(set(shipment_ids)))).all()
    names = dict(
        db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.id.in_({c.waived_by_id for c in charges} - {None})))
        .tuples()
        .all()
    )
    return {
        c.shipment_id: ChargeOut(
            zone=c.zone,
            size=c.size,
            size_by_hand=c.size_by_hand,
            price=c.price,
            price_by_hand=c.price_by_hand,
            waived=c.waived_at is not None,
            waived_by=names.get(c.waived_by_id),
            waived_at=c.waived_at,
        )
        for c in charges
    }
