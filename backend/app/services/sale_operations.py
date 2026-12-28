"""The step of a sale loaded in Pricing to Operaciones por Fuera (odoo-roadmap G): each document that ARCA issued for it
is an operation of origin 'pricing', beside GBP's and the PDFs', so the list, Métricas, offsets and sell in / sell out
read it like any other.

- Only documents issued in production: one of homologation is a test and never enters (owner, 28/12).
- Once per document. The same one from GBP or a PDF stays as a control (`ventas_fuera_gbp.vigencia`). One loaded in GBP
  by hand has another number: nothing is removed, a person is told (`possible_doubles`).
- An invoice, its credit note and the next invoice are three operations, each on its date: they add up to what stands.
- An issued document is final, so its operation is written once and never removed. Only the shipping cost moves.
- What it cost us to ship the sale counts once, when it is a real cost (owner, 28/12: «whenever we paid»): on the line
  that charges the shipping, or in a row of its own when nothing charges it or the charge was given back. It is on the
  oldest invoice that stands; with every one credited, on the last: it was paid all the same.
- A shipping cost that a person typed is the sale's, unless it is symbolic: one of $ 0 or $ 1
  (`envios_vinculados.COSTO_SIMBOLICO`, the same limit as GBP's sales) never beats the real one.
- A shipment that already counts in an invoice of GBP (`envios_vinculados`) does not count here.

The operation is tied to its document by its number, which both tables keep unique. The `odoo.invoices` worker calls
`sync`, Postgres only.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

from sqlalchemy import ColumnElement, String, and_, case, cast, exists, func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.odoo_cliente import OdooCliente
from app.models.producto import ProductoERP
from app.models.usuario import Usuario
from app.models.venta_fuera_pdf import VentaFueraOperacion, VentaFueraOperacionLinea
from app.models.venta_pedido import (
    EMITIDO,
    FACTURA,
    FUERA,
    NOTA_CREDITO,
    NOTA_DEBITO,
    PESOS,
    PRODUCCION,
    VentaDocumento,
    VentaDocumentoLinea,
    VentaPedido,
)
from app.services import cliente_contacto, clientes_alta, ventas_pedidos
from app.services.logistica_costo_service import costos_de_etiquetas
from app.services.permisos_service import PermisosService
from app.services.ventas_fuera_gbp.vigencia import EMPRESA_GBP, ORIGEN_PRICING, cuenta_en_metricas
from app.services.ventas_fuera_pdf import envios_vinculados
from app.services.ventas_fuera_pdf.costo_erp import costos_unitarios, precio_costo
from app.services.ventas_fuera_pdf.envios import lleva_el_envio
from app.services.ventas_fuera_pdf.overrides import APLICADO, override_de, precio_costo_manual
from app.services.ventas_fuera_pdf.resolucion import ORIGEN_CODIGO
from app.services.ventas_fuera_pdf.tn_envio import cp_de_etiqueta
from app.services.ventas_fuera_pdf.ventas import ENVIOS

logger = logging.getLogger(__name__)

PERMISO_ORDERS = "ventas_fuera.enter_orders"
INVOICE, CREDIT_NOTE = "Fc", "Nc"
_KINDS = {FACTURA: INVOICE, NOTA_CREDITO: CREDIT_NOTE, NOTA_DEBITO: "Nd"}
_NUMBER = re.compile(r"^(\d{5})-(\d{8})$")
ZERO, CENT = Decimal(0), Decimal("0.01")
# Two amounts of the same sale, rounded by different systems.
SAME_AMOUNT = Decimal(1)
# How long after its last invoice or shipment a sale's shipping cost is still looked at: it runs every few minutes.
SHIPPING_WINDOW = timedelta(days=90)

DOC, OP, LINE = VentaDocumento, VentaFueraOperacion, VentaFueraOperacionLinea


def sync(db: Session, today: Optional[date] = None) -> dict[str, int]:
    """Writes the operations that are missing and puts the shipping costs up to date (`SHIPPING_WINDOW`). The caller
    commits. What fails is logged, tried again the next time, and does not stop the rest."""
    done = {"operations": _add_missing(db), "shipping": 0}
    try:
        with db.begin_nested():
            done["shipping"] = _update_shipping(db, _recent(today or datetime.now(UTC).date()))
    except Exception:  # noqa: BLE001 - the operations are kept without it
        logger.exception("the shipping costs of the sales of Pricing were not updated")
    return {name: count for name, count in done.items() if count}


def _is_operation_of(document: Any) -> ColumnElement[bool]:
    """SQL: the operation is that document's (`VentaDocumento` or an alias of it), one that counts as a sale."""
    number = (
        func.lpad(cast(OP.punto_venta, String), 5, "0").concat("-").concat(func.lpad(cast(OP.numero, String), 8, "0"))
    )
    return and_(
        OP.origen == ORIGEN_PRICING,
        OP.tipo == case(_KINDS, value=document.clase),
        OP.letra == document.letra,
        number == document.numero,
        document.estado == EMITIDO,
        document.ambiente == PRODUCCION,
    )


# --- The operations ----------------------------------------------------------------------------------------------


def _add_missing(db: Session) -> int:
    rows = db.execute(
        select(DOC, VentaPedido.sm_id, OdooCliente.nombre)
        .join(VentaPedido, VentaPedido.id == DOC.pedido_id)
        .outerjoin(OdooCliente, OdooCliente.pricing_cust_id == DOC.receptor_cust_id)
        .where(
            VentaPedido.canal == FUERA,
            DOC.estado == EMITIDO,
            DOC.ambiente == PRODUCCION,
            ~exists().where(_is_operation_of(DOC)).correlate(DOC),
        )
        .options(selectinload(DOC.lineas))
        .order_by(DOC.id)
    ).all()
    items = {line.item_id for document, _, _ in rows for line in document.lineas}
    products = select(ProductoERP.item_id, ProductoERP.codigo).where(ProductoERP.item_id.in_(items))
    codes = {item_id: code for item_id, code in db.execute(products)}
    # The cost of the day of the document, as GBP's. The shipping has the carrier's instead.
    costs = costos_unitarios(
        db, {(ln.item_id, d.fecha) for d, _, _ in rows for ln in d.lineas if ln.item_id not in ENVIOS}
    )
    sellers = cliente_contacto.nombres_vendedores(db, sorted({s for _, s, _ in rows if s is not None}))
    added = 0
    for document, sm_id, customer in rows:
        number = _NUMBER.match(document.numero)
        if number is None:
            logger.error("document %s has a number that is not a document's: left out", document.id)
            continue
        document_id = document.id
        try:
            with db.begin_nested():
                db.add(_operation(document, number, sm_id, sellers.get(sm_id) or "", customer or "", codes, costs))
        except Exception:  # noqa: BLE001 - one of them does not hold the others back
            logger.exception("document %s was not added to the operations", document_id)
            continue
        added += 1
    return added


def _operation(
    document: VentaDocumento,
    number: re.Match[str],
    sm_id: Optional[int],
    seller: str,
    customer: str,
    codes: dict[int, Optional[str]],
    costs: dict,
) -> VentaFueraOperacion:
    """Amounts in pesos; a credit note's are negative, like GBP's."""
    sign = Decimal(-1 if document.clase == NOTA_CREDITO else 1)
    lines = []
    for ln in document.lineas:
        quantity = sign * ln.cantidad
        lines.append(
            VentaFueraOperacionLinea(
                renglon=ln.renglon,
                codigo=codes.get(ln.item_id),
                item_id=ln.item_id,
                item_origen=ORIGEN_CODIGO,
                articulo=ln.descripcion[:255],
                cantidad=quantity,
                moneda=PESOS,
                precio=_cents(quantity * ln.precio_neto * document.cotizacion),
                precio_costo=precio_costo(costs.get((ln.item_id, document.fecha)), quantity),
                precio_costo_pp=ZERO,
                # Its cost will be a carrier's, not GBP's placeholder (`envios._heredado`).
                precio_costo_pdf=ZERO if ln.item_id in ENVIOS else None,
            )
        )
    return VentaFueraOperacion(
        origen=ORIGEN_PRICING,
        empresa=EMPRESA_GBP,
        vendedor=seller[:100],
        sm_id=sm_id,
        cliente=customer[:255],
        cliente_codigo=str(document.receptor_cust_id),
        tipo=_KINDS[document.clase],
        letra=document.letra,
        punto_venta=int(number[1]),
        numero=int(number[2]),
        fecha=document.fecha,
        importe=_cents(sign * document.total * document.cotizacion),
        saldo=ZERO,
        total_lineas=sum((ln.precio for ln in lines), ZERO),
        recargo_financiero=ZERO,
        lineas=lines,
    )


def _cents(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


# --- What it cost to ship them -----------------------------------------------------------------------------------


def _shipments(db: Session, sale_ids: Iterable[int]) -> dict[int, list[tuple[EtiquetaEnvio, Decimal]]]:
    """Of each sale, its shipments in force with what the carrier charges, never an estimate."""
    tied = envios_vinculados.filas()
    in_gbp = (
        select(tied.c.etiqueta_id)
        .join(OP, OP.id == tied.c.operacion_id)
        .where(cuenta_en_metricas(OP.origen, OP.fecha), tied.c.etiqueta_id == EtiquetaEnvio.id)
    )
    labels = db.scalars(
        select(EtiquetaEnvio)
        .where(
            EtiquetaEnvio.sale_order_id.in_(list(sale_ids)),
            EtiquetaEnvio.flag_envio.is_(None),
            ~in_gbp.correlate(EtiquetaEnvio).exists(),
        )
        .order_by(EtiquetaEnvio.id)
        .execution_options(populate_existing=True)
    ).all()
    costs = costos_de_etiquetas(db, labels, {label.id: cp_de_etiqueta(label) for label in labels})
    of_sale: dict[int, list[tuple[EtiquetaEnvio, Decimal]]] = defaultdict(list)
    for label in labels:
        if costs.get(label.id):
            of_sale[label.sale_order_id].append((label, Decimal(costs[label.id])))
    return of_sale


def document_product(db: Session, line: VentaFueraOperacionLinea) -> int:
    """The product that the line has in its document; one that is not there is the row of a shipping nobody charged."""
    item_id = db.scalar(
        select(VentaDocumentoLinea.item_id)
        .join(DOC, DOC.id == VentaDocumentoLinea.documento_id)
        .join(OP, _is_operation_of(DOC))
        .where(OP.id == line.operacion_id, VentaDocumentoLinea.renglon == line.renglon)
    )
    return ENVIOS[0] if item_id is None else item_id


def restore_shipping(db: Session, operation_id: int) -> None:
    """The real shipping cost of the operation's sale, once a person changed or removed a cost there: at once, because
    `sync` no longer looks at an old sale. The caller commits. A failure is logged and does not stop the caller."""
    try:
        with db.begin_nested():
            for sale_id, _ in _sales_of(db, [operation_id]).values():
                _update_shipping(db, DOC.pedido_id == sale_id)
    except Exception:  # noqa: BLE001 - as `envios.costear_sin_bloquear`: the fix is saved all the same
        logger.exception("the shipping cost of operation %s was not restored", operation_id)


def _recent(today: date) -> ColumnElement[bool]:
    since = today - SHIPPING_WINDOW
    return or_(
        DOC.pedido_id.in_(select(VentaDocumento.pedido_id).where(VentaDocumento.fecha >= since)),
        DOC.pedido_id.in_(select(EtiquetaEnvio.sale_order_id).where(EtiquetaEnvio.fecha_envio >= since)),
    )


def _update_shipping(db: Session, which: ColumnElement[bool]) -> int:
    """Of the documents `which`. How many invoices changed."""
    costed = exists().where(LINE.operacion_id == OP.id, LINE.item_id.in_(ENVIOS), LINE.precio_costo != 0)
    shipped = exists().where(EtiquetaEnvio.sale_order_id == DOC.pedido_id)
    given_back, note = aliased(VentaDocumentoLinea), aliased(VentaDocumento)
    charge_given_back = (
        exists()
        .where(
            note.origen_id == DOC.id,
            note.clase == NOTA_CREDITO,
            note.estado == EMITIDO,
            given_back.documento_id == note.id,
            given_back.item_id.in_(ENVIOS),
        )
        .correlate(DOC)
    )
    rows = db.execute(
        select(DOC.pedido_id, OP, ventas_pedidos.is_credited(DOC), charge_given_back)
        .join(OP, _is_operation_of(DOC))
        .where(DOC.clase == FACTURA, which, or_(shipped.correlate(DOC), costed.correlate(OP)))
        .options(selectinload(OP.lineas))
        .order_by(DOC.id)
    ).all()
    # Another invoice of the sale may have no shipping cost yet: the shipment is of the sale, so all come together.
    of_sale: dict[int, list[tuple[VentaFueraOperacion, bool, bool]]] = defaultdict(list)
    for sale_id, operation, credited, returned in rows:
        of_sale[sale_id].append((operation, credited, returned))
    shipments = _shipments(db, of_sale)
    changed = 0
    for sale_id, invoices in of_sale.items():
        total = _cents(sum((cost for _, cost in shipments.get(sale_id, ())), ZERO))
        try:
            with db.begin_nested():
                sale_changed = _share_shipping(db, invoices, total)
        except Exception:  # noqa: BLE001 - one of them does not hold the others back
            logger.exception("the shipping cost of sale %s was not updated", sale_id)
            continue
        changed += sale_changed
    return changed


def _share_shipping(db: Session, invoices: list[tuple[VentaFueraOperacion, bool, bool]], total: Decimal) -> int:
    """The shipping cost of one sale, on the invoice that bears it. `invoices`: each with whether it is credited and
    whether its shipping charge was given back."""
    # Locked and read again: a cost that somebody types meanwhile is not written over.
    db.scalars(
        select(LINE)
        .where(LINE.operacion_id.in_([operation.id for operation, _, _ in invoices]), LINE.item_id.in_(ENVIOS))
        .order_by(LINE.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    standing = [operation for operation, credited, _ in invoices if not credited]
    bearer = standing[0] if standing else invoices[-1][0]
    typed = _typed_costs(db, [line for operation, _, _ in invoices for line in operation.lineas])
    if real := {line_id: cost for line_id, cost in typed.items() if not _is_symbolic(cost)}:
        total, typed = ZERO, real  # that cost is the one of the shipment, on whichever invoice it was typed
    elif total:
        typed = {}
    return sum(_put_shipping(op, total if op is bearer else ZERO, returned, typed) for op, _, returned in invoices)


def _typed_costs(db: Session, lines: Iterable[VentaFueraOperacionLinea]) -> dict[int, Decimal]:
    """`{line id: the cost that a person typed on it}`, of the shipping lines. The line itself may hold the real one."""
    typed = {}
    for line in lines:
        if line.item_id in ENVIOS and line.override_estado == APLICADO:  # hardly ever: a query for each is fine
            fix = override_de(db, line)
            if fix is not None and fix.costo_unitario is not None:
                typed[line.id] = precio_costo_manual(fix.costo_unitario, line.cantidad)
    return typed


def _is_symbolic(cost: Any) -> bool:
    return abs(cost) <= envios_vinculados.COSTO_SIMBOLICO


def _put_shipping(
    operation: VentaFueraOperacion, cost: Decimal, charge_given_back: bool, typed: dict[int, Decimal]
) -> bool:
    """The invoice's shipping cost, in one line. The lines in `typed` have the cost that a person gave them."""
    changed = False
    for ln in operation.lineas:
        if ln.id in typed and ln.precio_costo != typed[ln.id]:
            ln.precio_costo, changed = typed[ln.id], True
    ours = [ln for ln in operation.lineas if ln.item_id in ENVIOS and ln.id not in typed]
    own = next((ln for ln in ours if is_own_row(ln)), None)
    charges = [ln for ln in ours if ln is not own]
    carrier = None if charge_given_back else lleva_el_envio(charges)
    for ln in charges:
        due = cost if ln is carrier else ZERO
        if ln.precio_costo != due:
            ln.precio_costo, changed = due, True
    due = ZERO if carrier is not None else cost
    if own is None and due:
        operation.lineas.append(
            VentaFueraOperacionLinea(
                renglon=max(ln.renglon for ln in operation.lineas) + 1,
                item_id=ENVIOS[0],
                item_origen=ORIGEN_CODIGO,
                articulo=envios_vinculados.ARTICULO,
                cantidad=ZERO,
                moneda=PESOS,
                precio=ZERO,
                precio_costo=due,
                precio_costo_pp=ZERO,
                # What tells a carrier's cost from GBP's placeholder (`envios._heredado`).
                precio_costo_pdf=ZERO,
            )
        )
        return True
    if own is not None and not due:
        operation.lineas.remove(own)
        return True
    if own is not None and own.precio_costo != due:
        own.precio_costo, changed = due, True
    return changed


def is_own_row(line: Any) -> bool:
    """The row of a shipping that nothing charges: a line of a document always has units."""
    return line.item_id in ENVIOS and line.cantidad == 0 and line.precio == 0


# --- What the list adds to them ----------------------------------------------------------------------------------


def annotate(db: Session, usuario: Usuario, operations: list[dict], scope: Optional[Sequence[str]]) -> None:
    """On a page of `listado.listar`: the sale each one comes from (`sale_id`, for who may open it), the shipment behind
    its row, and the document it may be a double of (`possible_double`). `scope`: the sellers the user may see."""
    ids = [operation["id"] for operation in operations]
    ours = list(db.scalars(select(OP.id).where(OP.id.in_(ids), OP.origen == ORIGEN_PRICING)))
    sales = _sales_of(db, ours) if ours else {}
    doubles = possible_doubles(db, ids, scope)
    may_open = bool(sales) and PermisosService(db).tiene_permiso(usuario, PERMISO_ORDERS)
    own_seller = clientes_alta.vendedor_forzado(db, usuario) if may_open else None
    rows = [
        (sales[operation["id"]][0], line)
        for operation in operations
        if operation["id"] in sales
        for line in operation["lineas"]
        if line["item_id"] in ENVIOS and (_is_own_row(line) or _beat_a_symbolic_cost(line))
    ]
    shipments = _shipments(db, {sale_id for sale_id, _ in rows}) if rows else {}
    for sale_id, line in rows:
        labels = [label for label, _ in shipments.get(sale_id, ())]
        if not labels:
            continue
        line["fuente_costo_envio"] = envios_vinculados.FUENTE
        if not _is_own_row(line):
            line["envios_reales"] = [
                {"shipping_id": label.shipping_id, "fecha_envio": label.fecha_envio, "via": "venta"} for label in labels
            ]
        else:
            line["envio_vinculado"] = {
                "shipping_id": ", ".join(label.shipping_id for label in labels),
                "fecha_envio": labels[0].fecha_envio,
                "via": "venta",
            }
    for operation in operations:
        sale_id, sm_id = sales.get(operation["id"], (None, None))
        operation["sale_id"] = sale_id if may_open and own_seller in (None, sm_id) else None
        operation["possible_double"] = doubles.get(operation["id"])


def _is_own_row(line: dict) -> bool:
    """`is_own_row` of a line of the list."""
    return line["cantidad"] == 0 and line["precio"] == 0


def _beat_a_symbolic_cost(line: dict) -> bool:
    """A person typed $ 0 or $ 1 on it and it has the real cost."""
    fix = line["override"]
    typed = fix and fix["costo_unitario"]
    return typed is not None and _is_symbolic(typed * line["cantidad"]) and not _is_symbolic(line["precio_costo"])


def _sales_of(db: Session, operation_ids: Sequence[int]) -> dict[int, tuple[int, Optional[int]]]:
    """`{operation id: (its sale, the sale's seller)}`."""
    rows = db.execute(
        select(OP.id, DOC.pedido_id, VentaPedido.sm_id)
        .join(DOC, _is_operation_of(DOC))
        .join(VentaPedido, VentaPedido.id == DOC.pedido_id)
        .where(OP.id.in_(operation_ids))
    )
    return {operation_id: (sale_id, sm_id) for operation_id, sale_id, sm_id in rows}


def possible_doubles(db: Session, ids: Sequence[int], scope: Optional[Sequence[str]]) -> dict[int, str]:
    """An invoice of Pricing and one from GBP or a PDF with the same customer, day and amount, both counting and neither
    credited whole: maybe the same sale, loaded there by hand. `{operation id: the other document}`."""
    mine, other = aliased(OP), aliased(OP)

    def stands(invoice: Any) -> ColumnElement[bool]:
        # Pricing knows which invoice each note credits (below). Of the others only the customer and the amount say it.
        note = aliased(OP)
        credited = exists().where(
            invoice.origen != ORIGEN_PRICING,
            note.origen == invoice.origen,
            note.tipo == CREDIT_NOTE,
            note.cliente_codigo == invoice.cliente_codigo,
            note.fecha >= invoice.fecha,
            func.abs(note.importe + invoice.importe) <= SAME_AMOUNT,
        )
        return and_(
            invoice.tipo == INVOICE,
            cuenta_en_metricas(invoice.origen, invoice.fecha),
            ~credited.correlate(invoice),
        )

    consulta = (
        select(
            mine.id,
            case((mine.origen == ORIGEN_PRICING, mine.id), else_=other.id),
            other.tipo,
            other.letra,
            other.punto_venta,
            other.numero,
        )
        .join(
            other,
            and_(
                other.cliente_codigo == mine.cliente_codigo,
                other.fecha == mine.fecha,
                func.abs(other.importe - mine.importe) <= SAME_AMOUNT,
                (other.origen == ORIGEN_PRICING) != (mine.origen == ORIGEN_PRICING),
            ),
        )
        .where(mine.id.in_(list(ids)), stands(mine), stands(other))
        .order_by(mine.id, other.id.desc())
    )
    if scope is not None:
        consulta = consulta.where(other.vendedor.in_(list(scope)))
    found = db.execute(consulta).all()
    if not found:
        return {}
    standing = set(
        db.scalars(
            select(OP.id)
            .join(DOC, _is_operation_of(DOC))
            .where(OP.id.in_({ours for _, ours, *_ in found}), ~ventas_pedidos.is_credited(DOC))
        )
    )
    return {
        operation_id: f"{kind} {letter} {point:05d}-{number:08d}"
        for operation_id, ours, kind, letter, point, number in found
        if ours in standing
    }
