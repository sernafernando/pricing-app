"""What a cancelled parcel carries: its products, how many, and the serials that left in it.

The serials are those of our copy of GBP: of the invoice, and while there is none, of the order. What is wrong in that
copy is which units are FREE (`gbp_serials`); which ones are in a sale is right. The order's rows may keep one GBP
already took out, so another serial is never refused: it is asked.
A venta por fuera ticks its own units in Pricing (`sale_units`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models.commercial_transaction import CommercialTransaction
from app.models.mercadolibre_order_header import MercadoLibreOrderHeader
from app.models.sale_order_header import SaleOrderHeader
from app.models.sale_order_header_history import SaleOrderHeaderHistory
from app.models.tb_item import TBItem
from app.models.tb_item_serials import TbItemSerial
from app.models.tb_item_transaction_serials import TbItemTransactionSerial
from app.models.tb_sale_order_serial import TbSaleOrderSerial
from app.models.venta_pedido import VentaPedido
from app.services import sale_units, serial_units
from app.services.cancelled_in_transit.parcels import Parcel
from app.services.combos import componentes
from app.services.rma_venta_ml import productos_por_orden, sumar_productos

_GBP_COMPANY = 1


@dataclass
class Product:
    # 0: the line of ML has no product of ours.
    item_id: int
    name: str
    ean: str
    quantity: int
    needs_serial: bool
    serials: list[str] = field(default_factory=list)
    # The one sold that it is inside of, which has no serial of its own: a PC or a combo.
    part_of: Optional[int] = None

    @property
    def is_part(self) -> bool:
        return self.part_of is not None

    @property
    def sold_as(self) -> Optional[int]:
        """What is counted when it is read: any serial of a combo says that the combo is there."""
        return (self.part_of if self.is_part else self.item_id) or None


@dataclass
class Contents:
    products: list[Product]

    @property
    def units(self) -> int:
        """How many have to be read, as they were sold: a combo is one, not its parts."""
        return max(1, sum(p.quantity for p in self.products if not p.is_part))

    @property
    def needs_serial(self) -> bool:
        return any(p.needs_serial or p.serials for p in self.products)

    def sold(self, sold_as: Optional[int]) -> int:
        """How many of that one were sold."""
        return sum(p.quantity for p in self.products if not p.is_part and p.sold_as == sold_as) or 1

    def with_serial(self, serial: str) -> Optional[Product]:
        return next((p for p in self.products if serial.upper() in (s.upper() for s in p.serials)), None)

    def with_ean(self, ean: str) -> Optional[Product]:
        return next((p for p in self.products if p.ean.upper() == ean.upper() and not p.is_part), None)

    def with_item(self, item_ids: Collection[int]) -> Optional[Product]:
        return next((p for p in self.products if p.item_id in item_ids), None)


def read(db: Session, parcels: Sequence[Parcel]) -> dict[str, Contents]:
    return {**_of_ml(db, [p for p in parcels if p.order_ids]), **_of_sales(db, [p for p in parcels if p.sale_id])}


def _of_ml(db: Session, parcels: Sequence[Parcel]) -> dict[str, Contents]:
    order_ids = [i for p in parcels for i in p.order_ids]
    if not order_ids:
        return {}
    lines = productos_por_orden(db, order_ids)
    serials = _serials(db, order_ids)
    sold = {p.item_id for of in lines.values() for _, p in of}
    # A part of a combo here may be sold on its own in another parcel.
    names = _names(db, {item_id for of in serials.values() for item_id, _ in of})
    combos = componentes.componentes_de(db, sold - {0})
    need = serial_units.which_need(db, sold - {0})
    out = {}
    for parcel in parcels:
        mine: dict[int, list[str]] = defaultdict(list)
        for item_id, serial in dict.fromkeys(pair for i in parcel.order_ids for pair in serials.get(i, [])):
            mine[item_id].append(serial)
        products = [
            Product(p.item_id, p.descripcion, p.codigo, p.cantidad or 1, p.item_id in need, mine.pop(p.item_id, []))
            for p in sumar_productos([line for i in parcel.order_ids for line in lines.get(i, [])])
        ]
        for item_id, own in mine.items():
            code, name = names.get(item_id, (str(item_id), str(item_id)))
            products.append(Product(item_id, name, code, len(own), True, own, part_of=_box(products, item_id, combos)))
        out[parcel.shipping_id] = Contents(products)
    return out


def _box(products: Sequence[Product], item_id: int, combos: Mapping[int, Mapping[int, Decimal]]) -> int:
    """The one it is inside of. When we do not know what they are made of: one without a serial of its own."""
    sold = [p for p in products if not p.is_part]
    known = (p for p in sold if item_id in combos.get(p.item_id, ()))
    box = next(known, None) or next((p for p in sold if not p.serials), None) or next(iter(sold), None)
    return box.item_id if box else 0


def _of_sales(db: Session, parcels: Sequence[Parcel]) -> dict[str, Contents]:
    ids = {p.sale_id for p in parcels}
    if not ids:
        return {}
    lines = sale_units.lines_of(db, db.scalars(select(VentaPedido).where(VentaPedido.id.in_(ids))).all())
    out = {}
    for parcel in parcels:
        products = []
        for line in lines[parcel.sale_id]:
            made = line.kind == "parts"
            if made:
                products.append(Product(line.item_id, line.name, line.code, line.quantity, False))
            for part in line.parts:
                serials = [tick.serial for tick in part.serials]
                products.append(
                    Product(
                        part.item_id,
                        part.name,
                        part.code,
                        part.needed,
                        part.needs_serial,
                        serials,
                        part_of=line.item_id if made else None,
                    )
                )
        out[parcel.shipping_id] = Contents(products)
    return out


# --- GBP's serials -------------------------------------------------------------------------------------------------


def _serials(db: Session, order_ids: Sequence[int]) -> dict[int, list[tuple[int, str]]]:
    """(item, serial) of each order of ML."""
    orders: dict[int, int] = {
        header.mlo_id: int(header.mlorder_id)
        for header in db.execute(
            select(MercadoLibreOrderHeader.mlo_id, MercadoLibreOrderHeader.mlorder_id).where(
                MercadoLibreOrderHeader.comp_id == _GBP_COMPANY,
                MercadoLibreOrderHeader.mlorder_id.in_([str(i) for i in order_ids]),
            )
        )
    }
    if not orders:
        return {}
    invoiced = _units(
        db,
        select(CommercialTransaction.mlo_id, TbItemTransactionSerial.is_id)
        .join(
            TbItemTransactionSerial,
            and_(
                TbItemTransactionSerial.ct_transaction == CommercialTransaction.ct_transaction,
                TbItemTransactionSerial.comp_id == CommercialTransaction.comp_id,
            ),
        )
        .where(
            CommercialTransaction.comp_id == _GBP_COMPANY,
            CommercialTransaction.mlo_id.in_(orders),
            CommercialTransaction.borrado_en_gbp_at.is_(None),
        ),
    )
    ordered: dict[int, set[int]] = defaultdict(set)
    for model, alive in (
        (SaleOrderHeader, [SaleOrderHeader.soh_borrado_en_gbp_at.is_(None)]),
        (SaleOrderHeaderHistory, []),
    ):
        rows = _units(
            db,
            select(model.mlo_id, TbSaleOrderSerial.is_id)
            .join(
                TbSaleOrderSerial,
                and_(
                    TbSaleOrderSerial.soh_id == model.soh_id,
                    TbSaleOrderSerial.bra_id == model.bra_id,
                    TbSaleOrderSerial.comp_id == model.comp_id,
                ),
            )
            .where(model.comp_id == _GBP_COMPANY, model.mlo_id.in_(orders), *alive),
        )
        for mlo_id, units in rows.items():
            ordered[mlo_id] |= units
    units = {mlo_id: invoiced.get(mlo_id) or ordered.get(mlo_id) or set() for mlo_id in orders}
    wanted = {i for of in units.values() for i in of}
    names = {
        row.is_id: (row.item_id, row.is_serial)
        for row in db.execute(
            select(TbItemSerial.is_id, TbItemSerial.item_id, TbItemSerial.is_serial).where(
                TbItemSerial.comp_id == _GBP_COMPANY, TbItemSerial.is_id.in_(wanted)
            )
        )
        if row.is_serial
    }
    return {orders[mlo_id]: [names[i] for i in sorted(of) if i in names] for mlo_id, of in units.items()}


def _units(db: Session, query) -> dict[int, set[int]]:
    out: dict[int, set[int]] = defaultdict(set)
    for mlo_id, is_id in db.execute(query):
        if is_id is not None:
            out[mlo_id].add(is_id)
    return out


def _names(db: Session, item_ids: Iterable[int]) -> dict[int, tuple[str, str]]:
    rows = db.execute(
        select(TBItem.item_id, TBItem.item_code, TBItem.item_desc).where(
            TBItem.comp_id == _GBP_COMPANY, TBItem.item_id.in_(item_ids)
        )
    )
    return {item_id: (code or str(item_id), name or str(item_id)) for item_id, code, name in rows}
