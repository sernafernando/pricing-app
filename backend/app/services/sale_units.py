"""The units of a sale, ticked one by one before it is invoiced (odoo-roadmap I, sections 4 and 5; captures 7 to 11).

- A product with serial is ticked by the serial of each unit; one without, by its EAN, once per unit or once and then
  counted. A box without EAN is counted by hand, and the history says who did it.
- A PC or combo is opened into its parts, times the quantity. Shipping, services and discounts have nothing to scan.
- A unit is in one live sale, and out of the stock meanwhile (`serial_units.stock`). Annulling the sale gives it back,
  unless the boxes already left: then, as with any sale that was invoiced, it is free when the depot scans it back in
  Control Depósito and RMA marked it fit for sale (`give_back`). A credit note alone frees nothing.
- A serial nobody loaded here may be a unit of GBP: GBP is asked, live, and it goes in only if it is free there.
- A Prearmado is ticked with one scan of its code: all of its parts, or none. Its serials go nowhere else.
- The sale is not invoiced until everything is ticked and nothing is left over (`reasons`, read by
  `ventas_fuera_motivos`). Once it is, its units are locked.
- Whatever cannot be known is not guessed: without the list of parts nothing is ticked nor invoiced.

Off with "Seriar productos" (`serial_loading.switch`), or for the real products while it is on only for the trial
ones: nothing is scanned and nothing stops an invoice. Nothing here
writes in GBP. Only `scan` asks it, with no transaction open meanwhile. The callers commit. The main worker reads
`reasons`: this stays clear of the products listing.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import ColumnElement, Exists, and_, func, or_, select, update
from sqlalchemy.orm import InstrumentedAttribute, Session, selectinload

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.odoo_cliente import OdooCliente
from app.models.prearmado import Prearmado, PrearmadoSerial
from app.models.producto import ProductoERP
from app.models.rma_caso_item import RmaCasoItem
from app.models.rma_control_deposito_item import ControlDepoItem
from app.models.rma_seguimiento_opcion import RmaSeguimientoOpcion
from app.models.sale_unit import SaleUnit
from app.models.serial_unit import SerialUnit
from app.models.tb_item import TBItem
from app.models.tb_storage import TbStorage
from app.models.trial_product import FIRST_TRIAL_ITEM, TrialProduct, TrialProductPart
from app.models.usuario import Usuario
from app.models.venta_pedido import (
    ANULADO,
    EMITIDO,
    FACTURA,
    FUERA,
    VIVOS,
    VentaDocumento,
    VentaPedido,
    VentaPedidoLinea,
)
from app.schemas.sale_units import (
    AnswerOut,
    Choice,
    LeftOverOut,
    PartOut,
    SaleLineOut,
    SaleUnitsOut,
    ShipmentOut,
    TickOut,
    WaitingSale,
    WaitingSalesOut,
)
from app.services import (
    clientes_alta,
    document_history,
    gbp_serials,
    serial_loading,
    serial_units,
    trial_products,
    ventas_pedidos,
)
from app.services.combos.componentes import CombosNoSincronizados, componentes_de, exigir_combos_disponibles
from app.services.costo_si.lote import CATEGORIA_SERVICIOS
from app.services.document_history import SALES_ORDER
from app.services.gbp_serials import GbpSilent, GbpUnit
from app.services.serial_loading import Switch
from app.services.serial_units import SerialsRefused
from app.services.ventas_fuera_pdf.ventas import DESCUENTOS_SIN_COSTO, ENVIOS

# Far above the sales that wait for their invoice at once: the depot has to see all of them.
MAX_SALES = 1000
_GBP_COMPANY = 1
_EAN_LENGTHS = {8, 12, 13, 14}
NO_PARTS = "Todavía no se sabe con qué partes se arman los productos. Probá en unos minutos"
_NOTHING_ADDED = "No se sumó nada."
# GBP's depots a unit is sold from: Principal, Outlet, Producción and Showroom. Not R.M.A., Scrap, FULL and the rest.
_SELLING_DEPOTS = {1, 20, 22, 23}
# A Prearmado that still holds its serials; once consumed they are in an order of GBP, and GBP says so.
_HOLDING = ("pendiente", "en_proceso", "armado")
# What RMA calls fit for sale (`rma_seguimiento_opciones`, "apto_venta"). Any other one, or none, stays out of the stock.
_FIT_FOR_SALE = {"nuevo", "sí, pero con detalles", "outlet", "full"}


class _AskGbp(Exception):
    """What GBP has to say, by serial, before going on."""

    def __init__(self, serials: Iterable[str]) -> None:
        self.serials = set(serials)
        super().__init__()


# --- What a sale needs, and what it has ----------------------------------------------------------------------------


@dataclass
class _Ticked:
    lines: list[SaleLineOut]
    left_over: list[LeftOverOut]

    @property
    def parts(self) -> list[PartOut]:
        return [part for line in self.lines for part in line.parts]

    def totals(self, item_id: int) -> tuple[int, int]:
        """Ticked and needed of that product in the whole sale: it can be in two lines."""
        mine = [part for part in self.parts if part.item_id == item_id]
        return sum(part.done for part in mine), sum(part.needed for part in mine)


def _on_for(on: Optional[Switch], sale: VentaPedido) -> bool:
    """With it only for the trial products, a sale of real ones is as with it off. A sale never mixes them."""
    return on is not None and (not on.only_trial or any(trial_products.is_trial(line.item_id) for line in sale.lineas))


def read(db: Session, sale: VentaPedido) -> SaleUnitsOut:
    """The sale as whoever scans it sees it: no prices, and of the customer only the name."""
    if not _on_for(serial_loading.switch(db), sale):
        return SaleUnitsOut(id=sale.id, enabled=False)
    out = SaleUnitsOut(
        id=sale.id,
        enabled=True,
        can_change=_locked(db, sale) is None,
        customer=_customers(db, [sale]).get(sale.id, ""),
        shipment=_shipment(db, sale.id),
    )
    try:
        ticked = _ticked(db, [sale])[sale.id]
    except CombosNoSincronizados:
        return out.model_copy(update={"problem": NO_PARTS, "can_change": False})
    return out.model_copy(
        update={
            "needed": sum(part.needed for part in ticked.parts),
            "done": sum(part.done for part in ticked.parts),
            "missing": _missing(ticked.parts),
            "lines": ticked.lines,
            "left_over": ticked.left_over,
        }
    )


def _invoiced(*more: ColumnElement[bool], sale_id: InstrumentedAttribute[int] = VentaPedido.id) -> Exists:
    """The sale of the row has an invoice, or one on its way. `more`: which one."""
    return (
        select(VentaDocumento.id)
        .where(
            VentaDocumento.pedido_id == sale_id,
            VentaDocumento.clase == FACTURA,
            VentaDocumento.estado.in_(VIVOS),
            ~ventas_pedidos.is_credited(VentaDocumento),
            *more,
        )
        .exists()
    )


def waiting(db: Session, user: Usuario) -> WaitingSalesOut:
    """The sales with something to scan, the oldest first, among the last ones loaded; a user with a seller of their own
    sees only theirs. Raises `CombosNoSincronizados`."""
    on = serial_loading.switch(db)
    if on is None:
        return WaitingSalesOut(enabled=False, sales=[])
    own = clientes_alta.vendedor_forzado(db, user)
    sales = db.scalars(
        select(VentaPedido)
        .where(VentaPedido.canal == FUERA, VentaPedido.estado != ANULADO, ~_invoiced())
        .where(*([] if own is None else [VentaPedido.sm_id == own]))
        .where(*([VentaPedido.lineas.any(VentaPedidoLinea.item_id >= FIRST_TRIAL_ITEM)] if on.only_trial else []))
        .options(selectinload(VentaPedido.lineas))
        .order_by(VentaPedido.id.desc())
        .limit(MAX_SALES)
    ).all()
    customers, ticked = _customers(db, sales), _ticked(db, sales)
    return WaitingSalesOut(
        enabled=True,
        sales=[
            WaitingSale(
                id=sale.id,
                customer=customers.get(sale.id, ""),
                needed=sum(part.needed for part in parts),
                done=sum(part.done for part in parts),
                missing=missing,
            )
            for sale in reversed(sales)
            if (missing := _missing(parts := ticked[sale.id].parts))
        ],
    )


def reasons(db: Session, sale: VentaPedido) -> list[str]:
    """Why its units don't let it be invoiced; none while this is off."""
    if not _on_for(serial_loading.switch(db), sale):
        return []
    try:
        ticked = _ticked(db, [sale])[sale.id]
    except CombosNoSincronizados:
        return [NO_PARTS]
    found = []
    for line in ticked.lines:
        needed = sum(part.needed for part in line.parts)
        left = needed - sum(part.done for part in line.parts)
        if left == 0:
            continue
        if line.kind == "parts":
            what = _missing(line.parts)
        elif line.kind == "serial":
            what = f"{left} {'serie' if left == 1 else 'series'} de {needed}"
        else:
            what = f"pistolear {left} de {needed}"
        found.append(f"{line.name}: {'falta' if left == 1 else 'faltan'} {what}")
    for extra in ticked.left_over:
        units = len(extra.serials) + extra.counted
        found.append(f"{extra.name}: {'sobra' if units == 1 else 'sobran'} {units} de lo pistoleado")
    return found


def serials_of(db: Session, sale_id: int) -> dict[int, list[str]]:
    """The serials that go in a sale, by product, or by part for a PC: for its remito and the X. Also while it is off."""
    found: dict[int, list[str]] = defaultdict(list)
    for tick, serial in _live(db, [sale_id]):
        if serial is not None:
            found[tick.item_id].append(serial)
    return dict(found)


def lines_of(db: Session, sales: Sequence[VentaPedido]) -> dict[int, list[SaleLineOut]]:
    """What goes in the box of each sale: its products, opened into their parts, with the units ticked. No services."""
    return {sale_id: [line for line in of.lines if line.kind != "none"] for sale_id, of in _ticked(db, sales).items()}


def _ticked(db: Session, sales: Sequence[VentaPedido]) -> dict[int, _Ticked]:
    sold = {line.item_id for sale in sales for line in sale.lineas}
    boms = _boms(db, sold)
    parts = {item_id: _parts(boms, item_id) for item_id in sold}
    leaves = {leaf for of in parts.values() for leaf in of}
    goods = leaves - _not_goods(db, leaves)
    need = serial_units.which_need(db, goods)
    live: dict[int, list[tuple[SaleUnit, Optional[str]]]] = defaultdict(list)
    for tick, serial in _live(db, [sale.id for sale in sales]):
        live[tick.sale_id].append((tick, serial))
    products = _products(db, leaves | sold | {tick.item_id for ticks in live.values() for tick, _ in ticks})

    out = {}
    for sale in sales:
        serials: dict[int, list[TickOut]] = defaultdict(list)
        counted: Counter[int] = Counter()
        for tick, serial in live[sale.id]:
            if serial is None:
                counted[tick.item_id] += tick.quantity
            else:
                serials[tick.item_id].append(TickOut(id=tick.id, serial=serial, returned=tick.returned))
        lines = []
        for line in sale.lineas:
            rows = []
            for item_id, each in parts[line.item_id].items():
                if item_id not in goods:
                    continue
                needed = math.ceil(each * line.cantidad)
                # A product in two lines fills the first one, and then the other.
                mine, serials[item_id] = serials[item_id][:needed], serials[item_id][needed:]
                units = min(needed - len(mine), counted[item_id])
                counted[item_id] -= units
                code, name = products[item_id]
                own = item_id == line.item_id
                rows.append(
                    PartOut(
                        item_id=item_id,
                        code=code,
                        name=line.descripcion if own else name,
                        needs_serial=item_id in need,
                        needed=needed,
                        serials=mine,
                        counted=units,
                    )
                )
            if not rows:
                kind = "none"
            elif line.item_id in boms:
                kind = "parts"
            else:
                kind = "serial" if rows[0].needs_serial else "ean"
            lines.append(
                SaleLineOut(
                    item_id=line.item_id,
                    code=products[line.item_id][0],
                    name=line.descripcion,
                    quantity=math.ceil(line.cantidad),
                    kind=kind,
                    parts=rows,
                )
            )
        over = [i for i in dict.fromkeys([*serials, *counted]) if serials[i] or counted[i]]
        out[sale.id] = _Ticked(
            lines, [LeftOverOut(item_id=i, name=products[i][1], serials=serials[i], counted=counted[i]) for i in over]
        )
    return out


def _live(db: Session, sale_ids: Sequence[int]) -> list[tuple[SaleUnit, Optional[str]]]:
    """What is ticked on those sales. While its invoice stands, also what the customer gave back: it went out in it.
    An invoice made after it came back is another one, with other units."""
    left_in_it = _invoiced(VentaDocumento.creado_el <= SaleUnit.removed_at, sale_id=SaleUnit.sale_id)
    rows = db.execute(
        select(SaleUnit, SerialUnit.serial)
        .outerjoin(SerialUnit, SerialUnit.id == SaleUnit.serial_unit_id)
        .where(
            SaleUnit.sale_id.in_(sale_ids),
            or_(SaleUnit.removed_at.is_(None), and_(SaleUnit.returned, left_in_it)),
        )
        .order_by(SaleUnit.id)
        .execution_options(populate_existing=True)
    )
    return [(tick, serial) for tick, serial in rows]


def _boms(db: Session, item_ids: Iterable[int]) -> dict[int, dict[int, Decimal]]:
    """What each one is made of, and what its parts are made of, one level each."""
    boms: dict[int, dict[int, Decimal]] = {}
    seen: set[int] = set()
    pending = set(item_ids)
    if any(not trial_products.is_trial(i) for i in pending):
        exigir_combos_disponibles(db)
    while pending:
        seen |= pending
        found = componentes_de(db, [i for i in pending if not trial_products.is_trial(i)])
        for row in db.scalars(select(TrialProductPart).where(TrialProductPart.item_id.in_(pending))):
            found.setdefault(row.item_id, {})[row.part_item_id] = Decimal(row.quantity)
        boms |= found
        pending = {part for of in found.values() for part in of} - seen
    return boms


def _parts(boms: dict[int, dict[int, Decimal]], item_id: int, path: tuple[int, ...] = ()) -> dict[int, Decimal]:
    """The products that are scanned for one unit of it: itself, when it is made of nothing."""
    if item_id not in boms or item_id in path:
        return {item_id: Decimal(1)}
    total: dict[int, Decimal] = defaultdict(Decimal)
    for part, quantity in boms[item_id].items():
        for leaf, each in _parts(boms, part, (*path, item_id)).items():
            total[leaf] += each * quantity
    return dict(total)


def _not_goods(db: Session, item_ids: set[int]) -> set[int]:
    """Shipping, discounts and services. Among the trial products, the one that has no end: nobody counts its units."""
    services = db.scalars(
        select(TBItem.item_id).where(
            TBItem.item_id.in_(item_ids), TBItem.comp_id == _GBP_COMPANY, TBItem.cat_id == CATEGORIA_SERVICIOS
        )
    )
    trial = {i for i, product in trial_products.read(db, item_ids).items() if product.units is None}
    return (item_ids & {*ENVIOS, *DESCUENTOS_SIN_COSTO}) | set(services) | trial


def _products(db: Session, item_ids: set[int]) -> dict[int, tuple[str, str]]:
    """Code and name of each one, whatever happened to it."""
    found = {i: (str(i), str(i)) for i in item_ids}
    for model in (
        select(TBItem.item_id, TBItem.item_code, TBItem.item_desc).where(TBItem.comp_id == _GBP_COMPANY),
        select(ProductoERP.item_id, ProductoERP.codigo, ProductoERP.descripcion),
        select(TrialProduct.item_id, TrialProduct.code, TrialProduct.name),
    ):
        for item_id, code, name in db.execute(model.where(model.selected_columns[0].in_(item_ids))):
            found[item_id] = (code or found[item_id][0], name or found[item_id][1])
    return found


def _customers(db: Session, sales: Sequence[VentaPedido]) -> dict[int, str]:
    names = dict(
        db.execute(
            select(OdooCliente.pricing_cust_id, OdooCliente.nombre).where(
                OdooCliente.pricing_cust_id.in_({sale.pricing_cust_id for sale in sales})
            )
        )
        .tuples()
        .all()
    )
    return {sale.id: names.get(sale.pricing_cust_id) or "" for sale in sales}


def _shipment(db: Session, sale_id: int) -> Optional[ShipmentOut]:
    row = db.scalars(
        select(EtiquetaEnvio)
        .where(EtiquetaEnvio.sale_order_id == sale_id, EtiquetaEnvio.flag_envio.is_(None))
        .order_by(EtiquetaEnvio.id.desc())
        .limit(1)
    ).first()
    return row and ShipmentOut(day=row.fecha_envio, carrier=row.logistica.nombre if row.logistica else None)


def _missing(parts: Sequence[PartOut]) -> str:
    """ "1 monitor, 7 mouse y 1 disco": the first word of a name says what it is."""
    left: Counter[str] = Counter()
    for part in parts:
        if part.needed > part.done:
            left[part.name.split()[0].lower() if part.name.strip() else part.code] += part.needed - part.done
    words = [f"{units} {word}" for word, units in left.items()]
    return " y ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


# --- Scanning ----------------------------------------------------------------------------------------------------


def scan(db: Session, sale_id: int, code: str, user: Usuario, chosen: Optional[int] = None) -> AnswerOut:
    """One reading: the serial of a unit, the EAN of its box or the code of a Prearmado. It ticks it, or says why it
    doesn't. When GBP has to be asked, what was read so far is let go: nobody waits for GBP with the sale locked."""
    code = code.replace("\ufeff", "").strip()
    try:
        return _scan(db, sale_id, code, user, chosen, None)
    except _AskGbp as asked:
        lookup = gbp_serials.look_up(db, asked.serials)
        db.rollback()
    try:
        in_gbp = gbp_serials.ask(lookup)
    except GbpSilent:
        text = f"No se pudo saber si {code} está libre. {_NOTHING_ADDED} Probá de nuevo en un minuto."
        return AnswerOut(tone="warning", title="GBP no contestó", text=text)
    try:
        return _scan(db, sale_id, code, user, chosen, in_gbp)
    except _AskGbp:  # the Prearmado changed meanwhile
        text = f"Cambió mientras se consultaba GBP. {_NOTHING_ADDED} Pistolealo de nuevo."
        return AnswerOut(tone="warning", title="Probá de nuevo", text=text)


def _scan(
    db: Session,
    sale_id: int,
    code: str,
    user: Usuario,
    chosen: Optional[int],
    in_gbp: Optional[Mapping[str, list[GbpUnit]]],
) -> AnswerOut:
    """`in_gbp`: what GBP said of the serials it was asked for. Raises `_AskGbp` when it has to say something first."""
    sale, ticked = _take(db, sale_id)
    unit = db.scalars(
        select(SerialUnit)
        .where(func.upper(SerialUnit.serial) == code.upper(), SerialUnit.removed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if unit is not None and (unit.gbp_is_id is None or _tick_of(db, unit) is not None):
        return _scan_serial(db, sale, ticked, unit, user)
    if unit is None:
        built = db.scalars(
            select(Prearmado)
            .where(func.upper(Prearmado.codigo) == code.upper())
            .with_for_update(of=Prearmado)
            .execution_options(populate_existing=True)
        ).first()
        if built is not None:
            return _scan_built(db, sale, ticked, built, user, in_gbp)
    found = [] if unit is not None else _by_ean(db, code)
    if not found:
        # The trial products are not in GBP.
        if not any(part.needs_serial and not trial_products.is_trial(part.item_id) for part in ticked.parts):
            return _unknown(ticked, code)
        if in_gbp is None:
            raise _AskGbp([code])
        return _scan_gbp(db, sale, ticked, code, in_gbp.get(code.upper(), []), user)
    ours = [i for i in found if ticked.totals(i)[1]]
    if not ours:
        assembled = next((line for line in ticked.lines if line.item_id in found and line.kind == "parts"), None)
        if assembled is not None:
            text = f"Se arma con sus partes: pistoleá cada una. {_NOTHING_ADDED}"
            return AnswerOut(tone="warning", title=f"Es el producto correcto: {assembled.name}", text=text)
        return _of_another_product(ticked, found[0], _products(db, {found[0]})[found[0]][1])
    if len(ours) > 1 and chosen not in ours:
        names = _names(ticked)
        return AnswerOut(
            tone="warning",
            title="Ese EAN es de dos productos de esta venta",
            text="Elegí cuál es la caja:",
            choices=[Choice(item_id=i, name=names[i]) for i in ours],
        )
    item_id = chosen if chosen in ours else ours[0]
    part = next(part for part in ticked.parts if part.item_id == item_id)
    done, needed = ticked.totals(item_id)
    if done >= needed:
        return _complete(part, needed)
    if part.needs_serial:
        return AnswerOut(
            tone="warning",
            title="Es el producto correcto, falta la serie",
            text=f"{part.name} lleva serie: pistoleá el otro código de la caja.",
        )
    _add(db, sale, item_id, user)
    return _counted(part, done + 1, needed)


def count(db: Session, sale_id: int, item_id: int, quantity: int, by_hand: bool, user: Usuario) -> AnswerOut:
    """Several at once: the ones like the one just scanned, or those of a box without EAN."""
    sale, ticked = _take(db, sale_id)
    done, needed = ticked.totals(item_id)
    part = next((part for part in ticked.parts if part.item_id == item_id), None)
    if part is None:
        raise SerialsRefused("Ese producto ya no está en la venta")
    if part.needs_serial:
        raise SerialsRefused(f"{part.name} lleva serie: se pistolea una por una")
    if quantity > needed - done:
        raise SerialsRefused(f"De {part.name} {_left(needed - done)}. {_NOTHING_ADDED}")
    if not by_hand and not done:
        raise SerialsRefused(f"Primero pistoleá el EAN de {part.name}")
    _add(db, sale, item_id, user, quantity=quantity, by_hand=by_hand)
    how = "a mano, porque la caja no tiene EAN" if by_hand else "iguales al que pistoleó"
    document_history.record(db, SALES_ORDER, sale.id, f"Contó {quantity} de {part.name} {how}", user_id=user.id)
    return _counted(part, done + quantity, needed)


def take_out(db: Session, sale_id: int, tick_id: int, user: Usuario) -> None:
    """That unit with serial goes back to the stock."""
    sale, _ = _take(db, sale_id, whatever_it_needs=True)
    rows = [(tick, serial) for tick, serial in _live(db, [sale.id]) if tick.id == tick_id and serial is not None]
    if not rows:
        raise SerialsRefused("Esa serie ya no está en la venta")
    _remove(db, sale, rows[0][0].item_id, [rows[0][0].id], f"Sacó la serie {rows[0][1]} de", user)


def start_over(db: Session, sale_id: int, item_id: int, user: Usuario) -> None:
    """What was ticked of a product without serial goes to zero, to count it again."""
    sale, _ = _take(db, sale_id, whatever_it_needs=True)
    rows = [tick for tick, serial in _live(db, [sale.id]) if tick.item_id == item_id and serial is None]
    if not rows:
        raise SerialsRefused("De ese producto ya no hay nada pistoleado")
    units = sum(tick.quantity for tick in rows)
    _remove(db, sale, item_id, [tick.id for tick in rows], f"Volvió a cero {units} de", user)


def release_not_invoiced(db: Session) -> int:
    """This is being turned off: what was ticked on the sales without an invoice is free again, because from now on
    nobody could take it out one by one. The invoiced ones keep theirs. Returns how many sales. The caller commits."""
    # The turn of each sale first: one being invoiced right now has its invoice when the update looks.
    ticked = select(SaleUnit.sale_id).where(SaleUnit.removed_at.is_(None), SaleUnit.sale_id.is_not(None))
    locked = db.scalars(
        select(VentaPedido.id)
        # An annulled one that still has units: they left with the shipment, and nobody brought them back.
        .where(VentaPedido.id.in_(ticked), VentaPedido.estado != ANULADO, ~_invoiced())
        .order_by(VentaPedido.id)
        .with_for_update()
    ).all()
    not_invoiced = select(VentaPedido.id).where(VentaPedido.id.in_(locked), ~_invoiced())
    freed = db.scalars(
        update(SaleUnit)
        .where(SaleUnit.removed_at.is_(None), SaleUnit.sale_id.in_(not_invoiced))
        .values(removed_at=datetime.now(UTC))
        .returning(SaleUnit.sale_id)
        .execution_options(synchronize_session=False)
    )
    return len(set(freed))


def release(db: Session, sale_id: int, user_id: int) -> None:
    """The sale was annulled: its units are free again. The caller has the sale's turn."""
    db.execute(
        update(SaleUnit)
        .where(SaleUnit.sale_id == sale_id, SaleUnit.removed_at.is_(None))
        .values(removed_at=datetime.now(UTC), removed_by_id=user_id)
        .execution_options(synchronize_session=False)
    )


def give_back(db: Session, entry: ControlDepoItem, user_id: int) -> Optional[str]:
    """The customer returned it: free again once the depot scanned it back and RMA marked it fit for sale, whichever
    comes last. If RMA changes its mind it goes back to that sale, unless another one has it already. Returns what to
    tell whoever did it; None when that serial is in no sale of Pricing that left."""
    scanned = entry.pistoleado_depo_fecha
    if entry.estado != "deposito" or not entry.serial_number or scanned is None:
        return None
    unit = db.scalars(
        select(SerialUnit)
        .where(func.upper(SerialUnit.serial) == entry.serial_number.strip().upper(), SerialUnit.removed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if unit is None or entry.item_id not in (None, unit.item_id):
        return None
    tick = _tick_of(db, unit) or _last_returned(db, unit, scanned)
    # A return from before that sale says nothing of it.
    if tick is None or scanned < tick.created_at:
        return None
    sale = db.get(VentaPedido, tick.sale_id) if tick.sale_id else None
    if sale is not None and not _went_out(db, sale):
        return None
    fit = db.scalar(
        select(RmaSeguimientoOpcion.valor)
        .join(RmaCasoItem, RmaCasoItem.apto_venta_id == RmaSeguimientoOpcion.id)
        .where(RmaCasoItem.id == entry.rma_caso_item_id)
    )
    if (fit or "").strip().lower() not in _FIT_FOR_SALE:
        if tick.returned:
            tick.returned, tick.removed_at, tick.removed_by_id = False, None, None
            if sale is not None:
                what = f"La serie {unit.serial}, de {entry.numero_caso}, no quedó apta: no se puede vender"
                document_history.record(db, SALES_ORDER, sale.id, what, user_id=user_id)
            db.flush()
        return f"{unit.serial} todavía no se puede vender: falta que RMA la marque apta para la venta"
    if tick.returned:
        return None  # it was free already
    tick.returned, tick.removed_at, tick.removed_by_id = True, datetime.now(UTC), user_id
    if sale is not None:
        what = f"Volvió la serie {unit.serial}, por {entry.numero_caso}: se puede vender de nuevo"
        document_history.record(db, SALES_ORDER, sale.id, what, user_id=user_id)
    db.flush()
    return f"{unit.serial} se puede vender de nuevo"


def _went_out(db: Session, sale: VentaPedido) -> bool:
    """It was invoiced, also if it was credited later, or it was annulled with the boxes on their way."""
    issued = select(VentaDocumento.id).where(
        VentaDocumento.pedido_id == sale.id, VentaDocumento.clase == FACTURA, VentaDocumento.estado == EMITIDO
    )
    return sale.estado == ANULADO or bool(db.scalar(select(issued.exists())))


def _last_returned(db: Session, unit: SerialUnit, scanned: datetime) -> Optional[SaleUnit]:
    """The sale it came back from with that scan of the depot, if nothing has it since."""
    return db.scalars(
        select(SaleUnit)
        .where(SaleUnit.serial_unit_id == unit.id, SaleUnit.returned, SaleUnit.removed_at >= scanned)
        .order_by(SaleUnit.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    ).first()


def _tick_of(db: Session, unit: SerialUnit) -> Optional[SaleUnit]:
    """The sale it is in, or left in. With the unit's turn."""
    return db.scalars(
        select(SaleUnit)
        .where(SaleUnit.serial_unit_id == unit.id, SaleUnit.removed_at.is_(None))
        .execution_options(populate_existing=True)
    ).first()


def _take(db: Session, sale_id: int, *, whatever_it_needs: bool = False) -> tuple[VentaPedido, _Ticked]:
    """The sale with its turn, which comes before the one of any unit. `whatever_it_needs`: only to take out."""
    on = serial_loading.switch_until_saved(db)
    sale = ventas_pedidos.tomar(db, sale_id) if on else None
    if sale is None or not _on_for(on, sale):
        raise serial_loading.SerialsOff("Pistolear las unidades de una venta todavía no está encendido")
    if why := _locked(db, sale):
        raise SerialsRefused(why)
    return sale, _Ticked([], []) if whatever_it_needs else _ticked(db, [sale])[sale.id]


def _locked(db: Session, sale: VentaPedido) -> Optional[str]:
    if sale.estado == ANULADO:
        return "Esta venta está anulada"
    if ventas_pedidos.en_vigor(db, sale.id):
        return "Esta venta está facturada o facturándose: sus unidades no se cambian"
    return None


def _add(db: Session, sale: VentaPedido, item_id: int, user: Usuario, **more: object) -> None:
    db.add(SaleUnit(sale_id=sale.id, item_id=item_id, usuario_id=user.id, **more))
    db.flush()


def _remove(db: Session, sale: VentaPedido, item_id: int, ids: list[int], what: str, user: Usuario) -> None:
    db.execute(
        update(SaleUnit)
        .where(SaleUnit.id.in_(ids))
        .values(removed_at=datetime.now(UTC), removed_by_id=user.id)
        .execution_options(synchronize_session=False)
    )
    name = _products(db, {item_id})[item_id][1]
    document_history.record(db, SALES_ORDER, sale.id, f"{what} {name}", user_id=user.id)
    db.flush()


def _by_ean(db: Session, code: str) -> list[int]:
    """The products with that EAN: GBP keeps it as their code."""
    real = select(ProductoERP.item_id).where(func.upper(ProductoERP.codigo) == code.upper())
    trial = select(TrialProduct.item_id).where(TrialProduct.ean == code)
    return [*db.scalars(real.order_by(ProductoERP.item_id)), *db.scalars(trial)]


# --- What it answers (capture 11) --------------------------------------------------------------------------------


def _scan_serial(db: Session, sale: VentaPedido, ticked: _Ticked, unit: SerialUnit, user: Usuario) -> AnswerOut:
    done, needed = ticked.totals(unit.item_id)
    name = _names(ticked).get(unit.item_id) or _products(db, {unit.item_id})[unit.item_id][1]
    taken = _tick_of(db, unit)
    if taken is not None and taken.sale_id == sale.id:
        text = f"{unit.serial} ya cuenta en {name}. Van {done} de {needed}."
        return AnswerOut(tone="warning", title="Esa serie ya está en esta venta", text=text)
    if taken is not None and taken.sale_id is None:
        text = f"La serie {unit.serial} ya salió. Usá otra caja. {_NOTHING_ADDED}"
        return AnswerOut(tone="error", title="Esa unidad ya se vendió", text=text)
    if taken is not None:
        other = db.get(VentaPedido, taken.sale_id)
        own = clientes_alta.vendedor_forzado(db, user)
        customer = _customers(db, [other])[other.id] if own in (None, other.sm_id) else ""
        whose = f"La serie {unit.serial} es de {customer}. " if customer else ""
        text = f"{whose}Usá otra caja o sacala de allá primero."
        if _locked(db, other):
            text = f"{whose}Ya salió con esa venta. Si el cliente la devolvió, primero tiene que volver por Control "
            text += "Depósito, apta para la venta."
        return AnswerOut(tone="error", title=f"Esa unidad ya está en la venta N° {other.id}", text=text)
    if not needed:
        return _of_another_product(ticked, unit.item_id, name)
    if done >= needed:
        return _complete(next(part for part in ticked.parts if part.item_id == unit.item_id), needed)
    if holder := _held_by(db, unit.serial):
        return _in_a_built_one(unit.serial, holder)
    _add(db, sale, unit.item_id, user, serial_unit_id=unit.id)
    return AnswerOut(tone="success", title=f"Sumado: {name}", text=f"Serie {unit.serial}. Van {done + 1} de {needed}.")


def _scan_gbp(
    db: Session, sale: VentaPedido, ticked: _Ticked, code: str, units: list[GbpUnit], user: Usuario
) -> AnswerOut:
    """A serial nobody loaded here, with what GBP says of it now."""
    if not units:
        unknown = _unknown(ticked, code)
        return unknown.model_copy(update={"text": f"GBP tampoco la conoce como serie. {unknown.text}"})
    wanted = [unit for unit in units if ticked.totals(unit.item_id)[1]]
    if not wanted:
        other = units[0].item_id
        return _of_another_product(ticked, other, _products(db, {other})[other][1])
    unit = next((unit for unit in wanted if not _why_not(db, unit)), wanted[0])
    done, needed = ticked.totals(unit.item_id)
    if done >= needed:
        return _complete(next(part for part in ticked.parts if part.item_id == unit.item_id), needed)
    if why := _why_not(db, unit):
        return why
    row = serial_units.from_gbp(db, unit.serial, unit.item_id, unit.is_id, user)
    if row is None:
        return AnswerOut(tone="warning", title="Probá de nuevo", text=f"La estaban cargando recién. {_NOTHING_ADDED}")
    return _scan_serial(db, sale, ticked, row, user)


def _why_not(db: Session, unit: GbpUnit) -> Optional[AnswerOut]:
    """Why GBP doesn't let it be sold."""
    if unit.order is not None:
        title, why = "Esa unidad ya está en un pedido de GBP", f"está en el pedido {unit.order}"
    elif not unit.free:
        title, why = "Esa unidad no está libre en GBP", "figura como vendida o reservada"
    elif unit.stor_id not in _SELLING_DEPOTS:
        name = db.scalar(select(TbStorage.stor_desc).where(TbStorage.stor_id == unit.stor_id).limit(1))
        where = (
            f"está en el depósito {(name or str(unit.stor_id)).rstrip('.')}"
            if unit.stor_id is not None
            else "no está en ningún depósito"
        )
        title, why = "Esa unidad no está en un depósito de venta", where
    else:
        return None
    text = f"En GBP la serie {unit.serial} {why}. Usá otra caja. {_NOTHING_ADDED}"
    return AnswerOut(tone="error", title=title, text=text)


def _held_by(db: Session, serial: str) -> Optional[str]:
    """The code of the Prearmado that has it inside."""
    return db.scalar(
        select(Prearmado.codigo)
        .join(PrearmadoSerial, PrearmadoSerial.prearmado_id == Prearmado.id)
        .where(Prearmado.estado.in_(_HOLDING), func.upper(func.trim(PrearmadoSerial.serial)) == serial.upper())
        .order_by(Prearmado.id)
        .limit(1)
    )


def _in_a_built_one(serial: str, code: str) -> AnswerOut:
    text = f"La serie {serial} está adentro. Para vender ese equipo pistoleá {code}; si lo desarmaron, sacala de ahí "
    text += f"primero. {_NOTHING_ADDED}"
    return AnswerOut(tone="error", title=f"Esa unidad está en el prearmado {code}", text=text)


def _scan_built(
    db: Session,
    sale: VentaPedido,
    ticked: _Ticked,
    built: Prearmado,
    user: Usuario,
    in_gbp: Optional[Mapping[str, list[GbpUnit]]],
) -> AnswerOut:
    """A Prearmado: every part of one unit of its combo at once, or nothing."""
    code, name = built.codigo, _products(db, {built.combo_item_id})[built.combo_item_id][1]

    def refused(title: str, why: str) -> AnswerOut:
        return AnswerOut(tone="error", title=title, text=f"{why} {_NOTHING_ADDED}")

    if built.estado != "armado":
        why = {
            "consumido": "Ya salió en un pedido de GBP. Usá otro.",
            "anulado": "Está anulado: pistoleá sus partes una por una.",
        }.get(built.estado, "Primero hay que terminarlo en Prearmado.")
        return refused(
            f"El prearmado {code} no está armado" if built.estado != "consumido" else f"{code} ya salió", why
        )
    line = next((line for line in ticked.lines if line.item_id == built.combo_item_id and line.parts), None)
    if line is None:
        return _of_another_product(ticked, built.combo_item_id, name)

    goods = {part.item_id for part in line.parts}
    one = {i: math.ceil(each) for i, each in _parts(_boms(db, [line.item_id]), line.item_id).items() if i in goods}
    with_serial = {part.item_id for part in line.parts if part.needs_serial}
    inside: dict[int, list[str]] = defaultdict(list)
    for row in built.seriales:
        if row.requiere_serie and not (row.validado and row.serial):
            return refused(f"Al prearmado {code} le falta validar una serie", "Se corrige en Prearmado.")
        if row.requiere_serie:
            inside[row.componente_item_id].append(row.serial.strip())
    if {i: len(serials) for i, serials in inside.items()} != {i: one[i] for i in with_serial}:
        return refused(
            f"El prearmado {code} no tiene las partes de hoy", f"{name} se arma distinto: revisalo en Prearmado."
        )
    serials = [serial for of in inside.values() for serial in of]
    if len({serial.upper() for serial in serials}) != len(serials):
        return refused(f"El prearmado {code} tiene una serie repetida", "Se corrige en Prearmado.")

    rows = db.execute(
        select(SerialUnit, SaleUnit.sale_id, SaleUnit.id)
        .outerjoin(SaleUnit, and_(SaleUnit.serial_unit_id == SerialUnit.id, SaleUnit.removed_at.is_(None)))
        .where(func.upper(SerialUnit.serial).in_({s.upper() for s in serials}), SerialUnit.removed_at.is_(None))
        .order_by(SerialUnit.id)
        .with_for_update(of=SerialUnit)
        .execution_options(populate_existing=True)
    ).all()
    for unit, sale_id, tick_id in rows:
        if tick_id is not None and sale_id == sale.id:
            title = f"{code} ya está en esta venta"
            return AnswerOut(tone="warning", title=title, text=f"Su serie {unit.serial} ya cuenta. {_NOTHING_ADDED}")
        if tick_id is not None:
            where = f"la venta N° {sale_id}" if sale_id else "una venta anterior"
            return refused(f"{code} ya está en {where}", f"Tiene la serie {unit.serial}. Usá otro.")
    for item_id, units in one.items():
        done, needed = ticked.totals(item_id)
        if needed - done < units:
            part = next(part for part in line.parts if part.item_id == item_id)
            why = f"De {part.name} {_left(needed - done)}, y trae {units}. Sacá con la cruz lo que ya pistoleaste."
            return refused(f"{code} no entra entero en esta venta", why)

    own = {unit.serial.upper(): unit for unit, _, _ in rows if unit.gbp_is_id is None}
    asking = [serial for serial in serials if serial.upper() not in own]
    if asking and (in_gbp is None or any(serial.upper() not in in_gbp for serial in asking)):
        raise _AskGbp(asking)
    # In the same order for everyone, as in `serial_units.load_lines`.
    wanted = sorted((serial.upper(), item_id) for item_id, of in inside.items() for serial in of)
    from_gbp: dict[str, GbpUnit] = {}
    for serial, item_id in wanted:
        if serial in own:
            if own[serial].item_id != item_id:
                return refused(f"{code} no se puede vender", f"La serie {serial} está cargada en otro producto.")
            continue
        there = next((unit for unit in in_gbp[serial] if unit.item_id == item_id), None)
        if there is None:
            return refused(f"{code} no se puede vender", f"GBP no tiene la serie {serial} en esa parte.")
        if why := _why_not(db, there):
            return why.model_copy(update={"title": f"{code} no se puede vender"})
        from_gbp[serial] = there
    ready: dict[int, list[SerialUnit]] = defaultdict(list)
    for serial, item_id in wanted:
        unit = own.get(serial)
        if unit is None:
            there = from_gbp[serial]
            unit = serial_units.from_gbp(db, there.serial, item_id, there.is_id, user)
        if unit is None or (unit.gbp_is_id is not None and _tick_of(db, unit) is not None):
            # Somebody got it while GBP was answering: nothing of this stays.
            raise SerialsRefused(f"La serie {serial} se usó recién en otro lado. {_NOTHING_ADDED}")
        ready[item_id].append(unit)
    for item_id, units in one.items():
        for unit in ready.get(item_id, ()):
            _add(db, sale, item_id, user, serial_unit_id=unit.id)
        if item_id not in with_serial:
            _add(db, sale, item_id, user, quantity=units)
    document_history.record(db, SALES_ORDER, sale.id, f"Pistoleó el prearmado {code}: {name}", user_id=user.id)
    text = f"{code}: quedaron todas sus partes, con {len(serials)} {'serie' if len(serials) == 1 else 'series'}."
    return AnswerOut(tone="success", title=f"Sumado: {name}", text=text)


def _names(ticked: _Ticked) -> dict[int, str]:
    return {part.item_id: part.name for part in ticked.parts}


def _left(units: int) -> str:
    return "no falta ninguno" if units <= 0 else f"{'falta' if units == 1 else 'faltan'} {units}"


def _counted(part: PartOut, done: int, needed: int) -> AnswerOut:
    left = needed - done
    more = "Seguí pistoleando, o contá las que quedan:" if left else "Está completo."
    return AnswerOut(
        tone="success",
        title=f"Es el correcto: {part.name}",
        text=f"Van {done} de {needed}. {more}",
        item_id=part.item_id,
        left=left,
    )


def _complete(part: PartOut, needed: int) -> AnswerOut:
    title = f"Ya {'está' if needed == 1 else 'están'} {'el único' if needed == 1 else f'los {needed}'}: {part.name}"
    return AnswerOut(tone="error", title=title, text=f"Esta caja sobra. {_NOTHING_ADDED}")


def _of_another_product(ticked: _Ticked, item_id: int, name: str) -> AnswerOut:
    words = set(name.lower().split())
    pending = [part for part in ticked.parts if part.done < part.needed] or ticked.parts
    near = max(pending, key=lambda part: len(words & set(part.name.lower().split())), default=None)
    if near is not None and _is_variant(words, set(near.name.lower().split())):
        text = f"Esta venta lleva {near.name} ({near.code}). Si la caja es la correcta, el EAN está mal cargado: "
        text += "avisale a quien corrige productos."
        return AnswerOut(tone="error", title=f"Es otra variante: {name}", text=text)
    carries = f"Esta venta lleva {near.name} ({near.code}). " if len(_names(ticked)) == 1 else ""
    text = f"{carries}Dejá esa caja y buscá la otra. {_NOTHING_ADDED}"
    return AnswerOut(tone="error", title=f"No es de esta venta: es {name}", text=text)


def _is_variant(one: set[str], other: set[str]) -> bool:
    """The same name but for a word: another colour or size. Either way it is refused; this is only how it is said."""
    return len(one & other) >= 2 and len(one - other) == 1 == len(other - one)


def _unknown(ticked: _Ticked, code: str) -> AnswerOut:
    serials = {part.item_id: part.name for part in ticked.parts if part.needs_serial and part.done < part.needed}
    if not serials or (code.isdigit() and len(code) in _EAN_LENGTHS):
        text = "Si la caja trae un EAN que falta en Pricing, pedí que lo carguen en el producto. Si no trae ninguno, "
        text += "tocá «No tiene EAN»: elegís la línea, contás y queda anotado quién lo hizo a mano."
        return AnswerOut(tone="warning", title="Ese código no es de ningún producto", text=text)
    which = f"es {next(iter(serials.values()))}" if len(serials) == 1 else "es de esta venta"
    text = f"Si la caja {which}, cargala en «Seriar productos» y volvé a pistolear."
    return AnswerOut(tone="warning", title="Esa serie no está cargada en ningún producto", text=text)
