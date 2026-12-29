"""Units with serial: the stock is the count of serials, always (odoo-roadmap I, section 4).

- Loading a serial adds one unit, taking it out removes one. Nobody types a quantity.
- A purchase line never has more serials than the units Depósito counted on it (`pedido_compra_ingresos`, or
  `supplier_order_receipts` in an order made in Pricing, a `NewOrder`: the rules are the same). When a load brings more, none
  of it goes in: nobody can guess which ones are left over.
- A number belongs to one unit among all the products. A repeated one is refused, saying who has it.
- Only the maker's number: Pricing makes none up.
- A unit ticked on a sale (`services/sale_units`) is not in stock any more, and cannot be taken out from here; one that a
  customer returned is in stock again, and still cannot.
- A unit of GBP scanned in a sale (`gbp_is_id`) is not in this stock: it is in GBP's.

Nothing here writes in GBP or changes the stock any other screen uses. The callers commit.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, NamedTuple, Optional, Union
from zoneinfo import ZoneInfo

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Integer,
    Select,
    String,
    Subquery,
    and_,
    cast,
    func,
    null,
    or_,
    select,
    text,
    true,
    union_all,
)
from sqlalchemy.dialects.postgresql import array, insert
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.combo_componente import ComboComponente
from app.models.operador import Operador
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.producto import ProductoERP
from app.models.sale_unit import SaleUnit
from app.models.serial_unit import SerialUnit
from app.models.supplier_order import COUNT, SupplierOrder, SupplierOrderLine, SupplierOrderReceipt
from app.models.tb_item import TBItem
from app.models.tb_item_serials import TbItemSerial
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct
from app.models.usuario import Usuario
from app.services import trial_products
from app.services.combos.componentes import exigir_combos_disponibles
from app.services.costo_si.lote import CATEGORIA_SERVICIOS
from app.services.sell_in import order_sell_ins

MAX_LENGTH = 100
_GBP_COMPANY = 1
# GBP's way of saying "this product has no stock control".
_NO_STOCK_CONTROL = 99999999


class SerialsRefused(Exception):
    """The whole load is refused; the message is for the person."""


class TooManySerials(SerialsRefused):
    def __init__(self, serials: int, arrived: int, loaded: int, pending: int) -> None:
        self.serials, self.pending, self.left_over = serials, pending, serials - pending
        super().__init__(
            f"{'Sobra' if self.left_over == 1 else 'Sobran'} {self.left_over}: llegaron {arrived} y ya tienen serie "
            f"{loaded}"
        )


class NewOrder(NamedTuple):
    """An order made in Pricing (`supplier_orders`), where a purchase of today's is its plain id."""

    id: int


Purchase = Union[int, NewOrder]


def purchase_of(text: Union[int, str]) -> Purchase:
    """The purchase as the screens name it: today's by its number, a new one as "N12"."""
    named = str(text)
    return NewOrder(int(named[1:])) if named.startswith("N") else int(named)


def name_of(purchase: Purchase) -> Union[int, str]:
    return f"N{purchase.id}" if isinstance(purchase, NewOrder) else purchase


def in_turn(purchases: Iterable[Purchase]) -> list[Purchase]:
    """In the same order for everyone who takes the turn of several, so nobody waits for the other for ever."""
    return sorted(purchases, key=lambda one: (1, one.id) if isinstance(one, NewOrder) else (0, one))


class PurchaseLine(NamedTuple):
    """The line of a purchase, named as `pedido_compra_ingresos` names it. With its product: GBP can change the one of a
    line already counted. `pedido_id` is empty when the purchase was deleted, and in a new order, that has only the last
    two."""

    pedido_id: Optional[int]
    oc_comp_id: Optional[int]
    oc_bra_id: Optional[int]
    oc_poh_id: Optional[int]
    pod_id: Optional[int]
    item_id: int
    supplier_order_id: Optional[int] = None
    supplier_order_line_id: Optional[int] = None

    @property
    def purchase(self) -> Optional[Purchase]:
        return self.pedido_id if self.supplier_order_id is None else NewOrder(self.supplier_order_id)


@dataclass(frozen=True)
class LineUnits:
    line: PurchaseLine
    arrived: int
    serials: int

    @property
    def pending(self) -> int:
        """Arrived, without serial yet: visible, not for sale."""
        return self.arrived - self.serials


@dataclass(frozen=True)
class Rejected:
    serial: str
    code: Literal["empty", "long", "invisible", "repeated", "ean", "taken"]
    reason: str
    other_product: Optional[str] = None  # who has it, when it is not a unit of the product being loaded


@dataclass
class Loaded:
    units: list[SerialUnit] = field(default_factory=list)
    rejected: list[Rejected] = field(default_factory=list)
    # The ones that went in and GBP has in another product or already sold, with what to say. Having it there on this
    # product is the normal case while GBP is serialised too. Our copy is late: it warns, it doesn't refuse.
    in_gbp: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Difference:
    """A product whose units in GBP are not as many as its free serials there, in one depot."""

    stor_id: int
    item_id: int
    units: int
    serials: int


def _needs_serial(item_id: ColumnElement[int]) -> ColumnElement[bool]:
    """GBP's mark decides (`item_expser`; empty counts as "needs one", as in Prearmado). Combos and services never do:
    a combo's parts carry theirs. A trial product says it itself: GBP doesn't have it."""
    trial = select(TrialProduct.item_id).where(TrialProduct.item_id == item_id, TrialProduct.needs_serial)
    combo = select(ComboComponente.combo_item_id).where(
        ComboComponente.combo_item_id == item_id, ComboComponente.cantidad > 0
    )
    without = select(TBItem.item_id).where(
        TBItem.item_id == item_id,
        TBItem.comp_id == _GBP_COMPANY,
        or_(TBItem.item_expser.is_(False), TBItem.cat_id == CATEGORIA_SERVICIOS),
    )
    return or_(and_(item_id < FIRST_TRIAL_ITEM, ~combo.exists(), ~without.exists()), trial.exists())


def needs_serial(db: Session, item_id: int) -> bool:
    return item_id in which_need(db, [item_id])


def which_need(db: Session, item_ids: Iterable[int]) -> set[int]:
    """The products of those that need a serial. A trial one says it itself: GBP doesn't have it."""
    ids = set(item_ids)
    trial = {item_id for item_id, product in trial_products.read(db, ids).items() if product.needs_serial}
    real = sorted(i for i in ids if not trial_products.is_trial(i))
    if not real:
        return trial
    exigir_combos_disponibles(db)
    asked = select(func.unnest(array(real, type_=Integer)).label("item_id")).subquery()
    return trial | set(db.scalars(select(asked.c.item_id).where(_needs_serial(asked.c.item_id))))


def stock(db: Session, item_ids: Iterable[int]) -> dict[int, int]:
    """Units in stock per product: its serials that are in no sale. The only place that says it."""
    ids = set(item_ids)
    counted = db.execute(
        select(SerialUnit.item_id, func.count())
        .where(
            SerialUnit.item_id.in_(ids),
            SerialUnit.removed_at.is_(None),
            SerialUnit.gbp_is_id.is_(None),
            ~_sold().exists(),
        )
        .group_by(SerialUnit.item_id)
    )
    return {**dict.fromkeys(ids, 0), **{item_id: units for item_id, units in counted}}


def _sold() -> Select:
    return select(SaleUnit.id).where(SaleUnit.serial_unit_id == SerialUnit.id, SaleUnit.removed_at.is_(None))


def _arrived() -> Subquery:
    """Units Depósito counted, by purchase line, today's and the new ones."""
    ingreso, line, receipt = PedidoCompraIngreso, SupplierOrderLine, SupplierOrderReceipt
    key = [getattr(ingreso, name) for name in PurchaseLine._fields[:6]]
    todays = (
        select(
            *key,
            cast(null(), BigInteger).label("supplier_order_id"),
            cast(null(), BigInteger).label("supplier_order_line_id"),
            func.sum(ingreso.cantidad_recibida).label("units"),
        )
        .where(ingreso.pod_id.is_not(None), ingreso.item_id.is_not(None))
        .group_by(*key)
    )
    new = (
        select(
            *(cast(null(), column.type).label(column.key) for column in key[:5]),
            line.item_id,
            line.order_id,
            line.id,
            func.sum(receipt.quantity),
        )
        .join(receipt, receipt.line_id == line.id)
        .where(receipt.step == COUNT)
        .group_by(line.id)
    )
    return union_all(todays, new).subquery()


def _loaded() -> Subquery:
    """Serials loaded, by purchase line, the units already sold too: they came on it."""
    key = [getattr(SerialUnit, name) for name in PurchaseLine._fields]
    return select(*key, func.count().label("units")).where(SerialUnit.removed_at.is_(None)).group_by(*key).subquery()


def _same_line(one: Subquery, other: Subquery) -> ColumnElement[bool]:
    # The purchase by "=", which the database can join by; the rest can be empty on both sides.
    return and_(
        _purchase(one) == _purchase(other),
        *(one.c[name].is_not_distinct_from(other.c[name]) for name in PurchaseLine._fields[1:]),
    )


def _purchase(units: Subquery) -> ColumnElement[int]:
    """One number for each purchase: the new orders' are negative."""
    return func.coalesce(units.c.pedido_id, -units.c.supplier_order_id)


def _of(columns: Any, purchase: Purchase) -> ColumnElement[bool]:
    if isinstance(purchase, NewOrder):
        return columns.supplier_order_id == purchase.id
    return columns.pedido_id == purchase


def came_on(purchase: Purchase) -> ColumnElement[bool]:
    """The units of that purchase."""
    return _of(SerialUnit, purchase)


def of_purchase(db: Session, purchase: Purchase, only_with_serial: bool = False) -> list[LineUnits]:
    """Each line of a purchase that Depósito counted, with its units and its serials; also the products that don't need
    one, unless `only_with_serial`."""
    if only_with_serial:
        exigir_combos_disponibles(db)
    arrived, loaded = _arrived(), _loaded()
    rows = db.execute(
        select(*(arrived.c[name] for name in PurchaseLine._fields), arrived.c.units, func.coalesce(loaded.c.units, 0))
        # Said of both sides: it reads the serials of this purchase only, by its index.
        .outerjoin_from(arrived, loaded, and_(_of(loaded.c, purchase), _same_line(arrived, loaded)))
        .where(_of(arrived.c, purchase), *([_needs_serial(arrived.c.item_id)] if only_with_serial else ()))
        .order_by(arrived.c.oc_poh_id, arrived.c.pod_id, arrived.c.supplier_order_line_id, arrived.c.item_id)
    )
    return [LineUnits(PurchaseLine(*line), int(units), serials) for *line, units, serials in rows]


def pending_by_purchase(finished: bool = False) -> Subquery:
    """The purchases with units without serial, and with `finished` also the ones that have them all: how many products
    need one (`products`) and how many units miss it."""
    arrived, loaded = _arrived(), _loaded()
    missing = func.sum(func.greatest(arrived.c.units - func.coalesce(loaded.c.units, 0), 0))
    return (
        select(
            arrived.c.pedido_id,
            arrived.c.supplier_order_id,
            func.count().label("products"),
            cast(missing, Integer).label("missing"),
        )
        .outerjoin_from(arrived, loaded, _same_line(arrived, loaded))
        .where(_needs_serial(arrived.c.item_id))
        .group_by(arrived.c.pedido_id, arrived.c.supplier_order_id)
        .having(true() if finished else missing > 0)
        .subquery()
    )


def waiting(
    db: Session, purchases: Select, orders: Optional[Select] = None, item_ids: Optional[Iterable[int]] = None
) -> list[LineUnits]:
    """The lines with units without serial of those purchases of today's and those new orders, of those products or of
    any."""
    exigir_combos_disponibles(db)
    arrived, loaded = _arrived(), _loaded()
    done = func.coalesce(loaded.c.units, 0)
    rows = select(*(arrived.c[name] for name in PurchaseLine._fields), arrived.c.units, done)
    rows = rows.outerjoin_from(arrived, loaded, _same_line(arrived, loaded)).where(
        or_(
            arrived.c.pedido_id.in_(purchases),
            *([] if orders is None else [arrived.c.supplier_order_id.in_(orders)]),
        ),
        arrived.c.units > done,
        _needs_serial(arrived.c.item_id),
    )
    if item_ids is not None:
        rows = rows.where(arrived.c.item_id.in_(set(item_ids)))
    rows = rows.order_by(
        arrived.c.pedido_id,
        arrived.c.oc_poh_id,
        arrived.c.pod_id,
        arrived.c.supplier_order_id,
        arrived.c.supplier_order_line_id,
    )
    return [LineUnits(PurchaseLine(*line), int(units), serials) for *line, units, serials in db.execute(rows)]


def line_of(unit: SerialUnit) -> PurchaseLine:
    return PurchaseLine(*(getattr(unit, name) for name in PurchaseLine._fields))


def loaded_in(db: Session, purchase: Purchase) -> tuple[int, int]:
    """How many serials the purchase has, and of how many products."""
    serials, products = db.execute(
        select(func.count(), func.count(SerialUnit.item_id.distinct())).where(
            came_on(purchase), SerialUnit.removed_at.is_(None)
        )
    ).one()
    return serials, products


def load(
    db: Session, line: PurchaseLine, serials: Sequence[str], user: Usuario, operador_id: Optional[int] = None
) -> Loaded:
    """Give each serial to one unit of the line. A repeated or invalid one is left out with its reason and the rest go
    in; more serials than units without one, and nothing does (`SerialsRefused`)."""
    return load_lines(db, [line], serials, user, operador_id)


def load_lines(
    db: Session, lines: Sequence[PurchaseLine], serials: Sequence[str], user: Usuario, operador_id: Optional[int] = None
) -> Loaded:
    """`load` over the lines a purchase has of one product: they fill in order."""
    purchase, item_id = lines[0].purchase, lines[0].item_id
    lock_purchase(db, purchase)
    units = [u for u in of_purchase(db, purchase) if u.line in lines]
    if len(units) < len(lines):
        raise SerialsRefused("Ese producto todavía no se contó en la compra")
    if not needs_serial(db, item_id):
        raise SerialsRefused("Este producto no lleva serie")

    result = Loaded()
    clean = _clean(serials, result)
    # The box has the EAN's bars next to the serial's: reading the wrong ones would load a serial that is nobody's.
    for key, product in _products_by_ean(db, clean).items():
        result.rejected.append(Rejected(clean.pop(key), "ean", f"Es el EAN de {product}, no una serie"))
    places = [u.line for u in units for _ in range(u.pending)]
    adopted = _of_gbp(db, item_id, clean)
    known = {key: has for key, has in _who_has(db, clean).items() if key not in adopted}
    free = {key: serial for key, serial in clean.items() if key not in known}
    if len(free) > len(places):
        raise TooManySerials(len(free), sum(u.arrived for u in units), sum(u.serials for u in units), len(places))
    place = dict(zip(free, places))
    inserted: dict[str, SerialUnit] = {}
    for key, unit in adopted.items():
        unit.gbp_is_id, unit.usuario_id, unit.operador_id = None, user.id, operador_id
        for name, value in place[key]._asdict().items():
            setattr(unit, name, value)
        inserted[key] = unit
    db.flush()
    if new := [key for key in free if key not in adopted]:
        # In the same order for everyone: two loads that share numbers wait for each other instead of deadlocking.
        rows = db.scalars(
            insert(SerialUnit)
            .values(
                [
                    {
                        "serial": free[key],
                        "usuario_id": user.id,
                        "operador_id": operador_id,
                        **place[key]._asdict(),
                    }
                    for key in sorted(new)
                ]
            )
            .on_conflict_do_nothing()
            .returning(SerialUnit)
        )
        inserted |= {row.serial.upper(): row for row in rows}
        # Somebody loaded the same number in another purchase meanwhile.
        known |= _who_has(db, {key: serial for key, serial in free.items() if key not in inserted})
    result.units = [inserted[key] for key in clean if key in inserted]
    result.in_gbp = {clean[key]: notice for key, notice in _odd_in_gbp(db, item_id, list(inserted)).items()}
    for key, serial in clean.items():
        if key not in inserted:
            owner, name, reason = known.get(key, (item_id, "", "Otra persona la estaba cargando, probá de nuevo"))
            result.rejected.append(Rejected(serial, "taken", reason, name if owner != item_id else None))
    return result


def take_out(db: Session, unit_id: int, user: Usuario, operador_id: Optional[int] = None) -> SerialUnit:
    """The serial was a mistake: one unit less in stock, back to "falta seriar". It stays in the history."""
    # The purchase first, as whoever loads one or undoes the whole control: nobody waits for the other for ever.
    first = db.get(SerialUnit, unit_id)
    if first is not None and (purchase := line_of(first).purchase) is not None:
        lock_purchase(db, purchase)
    unit = db.scalar(
        select(SerialUnit).where(SerialUnit.id == unit_id).with_for_update().execution_options(populate_existing=True)
    )
    if unit is None or unit.removed_at is not None:
        raise SerialsRefused("Esa serie ya no está cargada")
    if sold := _in_sales(db, [unit]):
        first = "" if any(back for _, back in sold) else ". Primero sacala de la venta"
        raise SerialsRefused(f"No se puede sacar: {_say(sold)}{first}")
    unit.removed_at = datetime.now(UTC)
    unit.removed_by_id = user.id
    unit.removed_operador_id = operador_id
    db.flush()
    return unit


def take_out_all(db: Session, purchase: Purchase, user: Usuario) -> list[SerialUnit]:
    """Every serial of the purchase, whose turn the caller already has (`lock_purchase`). They stay in the history. If
    some unit is in a sale, sold, delivered or returned, none comes out: `SerialsRefused` says which ones and where."""
    units = list(
        db.scalars(
            select(SerialUnit)
            .where(came_on(purchase), SerialUnit.removed_at.is_(None))
            .order_by(SerialUnit.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if sold := _in_sales(db, units):
        raise SerialsRefused(
            f"No se tocó nada: {_say(sold)}. Las series que ya pasaron por una venta no se pueden sacar"
        )
    now = datetime.now(UTC)
    for unit in units:
        unit.removed_at, unit.removed_by_id = now, user.id
    db.flush()
    return units


def _in_sales(db: Session, units: Sequence[SerialUnit]) -> dict[tuple[Optional[int], bool], list[str]]:
    """The serials of those units that are in a sale or came back from one, by sale and whether they came back. With the
    units locked: nobody is ticking one meanwhile."""
    by_id = {unit.id: unit.serial for unit in units}
    sold: dict[tuple[Optional[int], bool], list[str]] = {}
    for sale_id, returned, unit_id in db.execute(
        select(SaleUnit.sale_id, SaleUnit.returned, SaleUnit.serial_unit_id)
        .where(SaleUnit.serial_unit_id.in_(by_id), or_(SaleUnit.removed_at.is_(None), SaleUnit.returned))
        .order_by(SaleUnit.sale_id, SaleUnit.returned, SaleUnit.serial_unit_id)
        .distinct()
    ):
        sold.setdefault((sale_id, returned), []).append(by_id[unit_id])
    return sold


def _say(sold: dict[tuple[Optional[int], bool], list[str]]) -> str:
    said = []
    for (sale_id, returned), serials in sold.items():
        one = len(serials) == 1
        verb = ("volvió de" if one else "volvieron de") if returned else ("está en" if one else "están en")
        said.append(f"{', '.join(serials)} {verb} {f'la venta N° {sale_id}' if sale_id else 'una venta anterior'}")
    return "; ".join(said)


def from_gbp(db: Session, serial: str, item_id: int, is_id: int, user: Usuario) -> Optional[SerialUnit]:
    """The unit of that number, that GBP has free, with its turn. None: meanwhile somebody loaded it in Pricing, and
    what GBP says is not what decides any more."""
    db.execute(
        insert(SerialUnit)
        .values(serial=serial, item_id=item_id, gbp_is_id=is_id, usuario_id=user.id)
        .on_conflict_do_nothing()
    )
    unit = db.scalars(
        select(SerialUnit)
        .where(func.upper(SerialUnit.serial) == serial.upper(), SerialUnit.removed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if unit is None or unit.gbp_is_id is None:
        return None
    unit.item_id, unit.gbp_is_id = item_id, is_id
    db.flush()
    return unit


def lines_over(db: Session) -> list[LineUnits]:
    """Purchase lines with more serials than units arrived, also when none did or the purchase is gone. The rule keeps
    it empty: a row here is an error. A loose unit, which never came on a line, is not one."""
    arrived, loaded = _arrived(), _loaded()
    units = func.coalesce(arrived.c.units, 0)
    rows = db.execute(
        select(*(loaded.c[name] for name in PurchaseLine._fields), units, loaded.c.units)
        .outerjoin_from(loaded, arrived, _same_line(loaded, arrived))
        .where(loaded.c.units > units, func.coalesce(loaded.c.pod_id, loaded.c.supplier_order_line_id).is_not(None))
        .order_by(loaded.c.pedido_id, loaded.c.pod_id, loaded.c.supplier_order_line_id, loaded.c.item_id)
    )
    return [LineUnits(PurchaseLine(*line), int(came), serials) for *line, came, serials in rows]


def gbp_differences(db: Session) -> list[Difference]:
    """Active products that need a serial whose units in GBP are not its free serials there, by depot. It reads our
    copy, which can mark as free a serial that already left: a list to look into, never a correction."""
    rows = db.execute(
        text(
            """
            WITH need AS (
                SELECT p.item_id FROM productos_erp p JOIN tb_item t ON t.item_id = p.item_id AND t.comp_id = :company
                WHERE p.activo AND t.item_expser IS NOT FALSE AND t.cat_id IS DISTINCT FROM :services
                  AND NOT EXISTS (SELECT 1 FROM combo_componentes c WHERE c.combo_item_id = p.item_id AND c.cantidad > 0)
            ), serials AS (
                SELECT s.item_id, s.stor_id, count(*) AS free FROM tb_item_serials s JOIN need USING (item_id)
                WHERE s.comp_id = :company AND s.is_available AND s.stor_id IS NOT NULL GROUP BY 1, 2
            ), units AS (
                SELECT d.item_id, d.stor_id, d.stock FROM stock_por_deposito d JOIN need USING (item_id)
                WHERE d.stock < :no_control
            )
            SELECT stor_id, item_id, coalesce(stock, 0), coalesce(free, 0)
            FROM units FULL JOIN serials USING (item_id, stor_id)
            WHERE coalesce(stock, 0) <> coalesce(free, 0)
            ORDER BY stor_id, item_id
            """
        ),
        {"company": _GBP_COMPANY, "services": CATEGORIA_SERVICIOS, "no_control": _NO_STOCK_CONTROL},
    )
    return [Difference(*row) for row in rows]


def lock_purchase(db: Session, purchase: Purchase) -> None:
    """The same turn as counting the purchase and undoing that count (`recepcion_service`, `supplier_order_reception`)."""
    if isinstance(purchase, NewOrder):
        db.execute(select(SupplierOrder.id).where(SupplierOrder.id == purchase.id).with_for_update())
        return
    order_sell_ins.lock(db, purchase)
    db.execute(select(PedidoCompra.id).where(PedidoCompra.id == purchase).with_for_update())


def _clean(serials: Sequence[str], result: Loaded) -> dict[str, str]:
    """The serials as they are stored, by the key that tells two apart (capitals don't)."""
    clean: dict[str, str] = {}
    for raw in serials:
        serial = raw.replace("\ufeff", "").strip()  # the mark many TXT files start with
        if not serial:
            result.rejected.append(Rejected(raw, "empty", "Está vacía"))
        elif len(serial) > MAX_LENGTH:
            result.rejected.append(Rejected(serial, "long", f"Tiene más de {MAX_LENGTH} caracteres"))
        elif any(_invisible(char) for char in serial):
            result.rejected.append(
                Rejected(serial, "invisible", "Tiene un carácter que no se ve. Leela de nuevo o escribila")
            )
        elif serial.upper() in clean:
            result.rejected.append(Rejected(serial, "repeated", "Está repetida en esta carga"))
        else:
            clean[serial.upper()] = serial
    return clean


def _invisible(char: str) -> bool:
    """Controls, format marks, odd spaces and loose accents: two serials that look the same would be two units."""
    return char != " " and unicodedata.category(char)[0] in "CZM"


def _odd_in_gbp(db: Session, item_id: int, keys: Sequence[str]) -> dict[str, str]:
    """What to say of the numbers GBP has in another product, or only as sold, by key."""
    if not keys:
        return {}
    key = func.upper(TbItemSerial.is_serial)
    here = TbItemSerial.item_id == item_id
    rows = db.execute(
        select(
            key,
            func.bool_or(here),
            func.bool_or(and_(here, TbItemSerial.is_available.is_not(False))),
            func.min(func.coalesce(TBItem.item_desc, cast(TbItemSerial.item_id, String))).filter(~here),
        )
        .outerjoin(TBItem, (TBItem.item_id == TbItemSerial.item_id) & (TBItem.comp_id == TbItemSerial.comp_id))
        .where(key.in_(keys), TbItemSerial.comp_id == _GBP_COMPANY, TbItemSerial.item_id.is_not(None))
        .group_by(key)
    )
    return {
        serial: "En GBP esta serie ya salió" if mine else f"En GBP esta serie es de otro producto: {other}"
        for serial, mine, free, other in rows
        if not free
    }


def _products_by_ean(db: Session, codes: dict[str, str]) -> dict[str, str]:
    """The products whose code is one of these: GBP keeps the EAN there."""
    rows = db.execute(
        select(func.upper(ProductoERP.codigo), func.min(ProductoERP.descripcion))
        .where(func.upper(ProductoERP.codigo).in_(list(codes)))
        .group_by(func.upper(ProductoERP.codigo))
    )
    trial = {code: name for code, (_, name) in trial_products.by_ean(db, codes).items()}
    return trial | {code: name for code, name in rows}


def _of_gbp(db: Session, item_id: int, serials: dict[str, str]) -> dict[str, SerialUnit]:
    """The units of this product that were scanned in a sale before anybody loaded them: loading makes them Pricing's,
    in the sale or out of it. With their turn."""
    rows = db.scalars(
        select(SerialUnit)
        .where(
            func.upper(SerialUnit.serial).in_(list(serials)),
            SerialUnit.item_id == item_id,
            SerialUnit.gbp_is_id.is_not(None),
            SerialUnit.removed_at.is_(None),
        )
        .order_by(SerialUnit.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return {unit.serial.upper(): unit for unit in rows}


def _who_has(db: Session, serials: dict[str, str]) -> dict[str, tuple[int, str, str]]:
    """For each number that a unit already has: its product, by id and name, and the reason that says who loaded it."""
    if not serials:
        return {}
    rows = db.execute(
        select(
            func.upper(SerialUnit.serial),
            SerialUnit.item_id,
            func.coalesce(TBItem.item_desc, TrialProduct.name),
            func.coalesce(Operador.nombre, Usuario.nombre),
            SerialUnit.created_at,
        )
        .outerjoin(Usuario, Usuario.id == SerialUnit.usuario_id)
        .outerjoin(Operador, Operador.id == SerialUnit.operador_id)
        .outerjoin(TBItem, (TBItem.item_id == SerialUnit.item_id) & (TBItem.comp_id == _GBP_COMPANY))
        .outerjoin(TrialProduct, TrialProduct.item_id == SerialUnit.item_id)
        .where(func.upper(SerialUnit.serial).in_(list(serials)), SerialUnit.removed_at.is_(None))
    )
    return {
        key: (
            item_id,
            name or str(item_id),
            f"Es de {name or item_id}: {f'la cargó {who} el' if who else 'está desde el'} "
            f"{when.astimezone(ZoneInfo(BUSINESS_TIMEZONE)):%d/%m/%Y %H:%M}",
        )
        for key, item_id, name, who, when in rows
    }
