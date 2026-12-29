"""Purchase orders made in Pricing (odoo-roadmap N): making, approving, correcting and cancelling them.

The rules are those of today's Compras, copied and not shared, so a change here can't break it nor the other way round
(a test keeps this module from importing its services). What is different:
- The amount is the sum of the lines, always worked out here.
- A correction is approved again if the total or the products change; today's looks only at the total.
- Nothing of money: what was paid and what is owed live in Odoo.

Every change takes the order's row first (`take`). The caller commits.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models.empresa import Empresa
from app.models.supplier_order import (
    APPROVED,
    CANCELLED,
    DRAFT,
    ON_ACCOUNT,
    PENDING,
    REJECTED,
    SupplierOrder,
    SupplierOrderEvent,
    SupplierOrderLine,
    SupplierOrderReceipt,
    TrialSupplier,
)
from app.models.tb_storage import TbStorage
from app.models.tipo_cambio import TipoCambio
from app.models.trial_product import TrialProduct
from app.models.usuario import Usuario
from app.schemas.supplier_order import LineIn, OrderCorrect, OrderCreate, OrderUpdate
from app.services import supplier_order_attachments, trial_products
from app.services.numeracion_service import TZ_ARGENTINA, generar_siguiente_numero

CENT = Decimal("0.01")
COMPANY_IN_GBP = 1
# After the approval only the papers change: nothing of what was approved.
EDITABLE_APPROVED = {"invoice_number", "payment_date", "notes", "invoice_documents", "order_documents"}
# action: (from, to, what is written in its history)
STEPS: dict[str, tuple[str, str, str]] = {
    "send": (DRAFT, PENDING, "enviado_aprobacion"),
    "approve": (PENDING, APPROVED, "aprobado"),
    "send_back": (PENDING, REJECTED, "rechazado"),
    "reject": (PENDING, CANCELLED, "cancelado"),
    "reopen": (REJECTED, DRAFT, "reabierto"),
}
CANCELLABLE = {DRAFT, REJECTED, APPROVED}


def _bad(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def take(db: Session, order_id: int) -> SupplierOrder:
    """The order, with nobody else changing it until this transaction ends."""
    query = select(SupplierOrder).where(SupplierOrder.id == order_id).with_for_update()
    order = db.scalar(query.execution_options(populate_existing=True))
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pedido no encontrado")
    return order


def note(db: Session, order: SupplierOrder, kind: str, user_id: int, **data: Any) -> None:
    db.add(SupplierOrderEvent(order_id=order.id, kind=kind, user_id=user_id, data=data))


ALREADY_HERE = "El pedido ya tiene mercadería recibida: primero hay que deshacer la recepción"


def _nothing_received(db: Session, order: SupplierOrder) -> None:
    """What arrived is in the warehouse: the order can't change under it."""
    lines = select(SupplierOrderLine.id).where(SupplierOrderLine.order_id == order.id)
    arrived = select(SupplierOrderReceipt.id).where(SupplierOrderReceipt.line_id.in_(lines)).limit(1)
    if order.reception or db.scalar(arrived):
        raise _conflict(ALREADY_HERE)


def _check_company(db: Session, company_id: int) -> None:
    company = db.get(Empresa, company_id)
    if company is None or not company.activo:
        raise _bad("Esa empresa no existe o no está activa")


def _check_supplier(db: Session, supplier_id: int) -> None:
    supplier = db.get(TrialSupplier, supplier_id)
    if supplier is None or not supplier.active:
        raise _bad("Ese proveedor no existe o no está activo")


def _rate(db: Session, currency: str, rate: Decimal | None) -> Decimal | None:
    """Pesos have none. Dollars take the one given or today's sale rate; None if it was not loaded yet."""
    if currency == "ARS":
        if rate is not None:
            raise _bad("El tipo de cambio es solo para pedidos en dólares")
        return None
    if rate is not None:
        return rate
    of_today = db.scalar(
        select(TipoCambio.venta)
        .where(TipoCambio.moneda == "USD", TipoCambio.fecha == datetime.now(TZ_ARGENTINA).date())
        .order_by(TipoCambio.id.desc())
        .limit(1)
    )
    return Decimal(str(of_today)) if of_today else None


def _number(db: Session, company_id: int) -> str:
    return generar_siguiente_numero(db, tipo="compra_nueva", empresa_id=company_id)[0]


def _lines(db: Session, wanted: list[LineIn], already: Iterable[int] = ()) -> list[SupplierOrderLine]:
    """`already`: the products the order had, valid even if they were retired since."""
    products = trial_products.read(db, (ln.item_id for ln in wanted))
    kept = set(already)
    warehouses = set(
        db.scalars(
            select(TbStorage.stor_id).where(
                TbStorage.comp_id == COMPANY_IN_GBP,
                TbStorage.stor_id.in_({ln.warehouse_id for ln in wanted}),
                TbStorage.stor_disabled.isnot(True),
            )
        )
    )
    rows = []
    for ln in wanted:
        product = products.get(ln.item_id)
        if product is None or not (product.active or ln.item_id in kept):
            raise _bad(f"El producto {ln.item_id} no es uno de prueba o no está activo")
        if ln.warehouse_id not in warehouses:
            raise _bad(f"El depósito {ln.warehouse_id} no existe o está deshabilitado")
        net = ln.quantity * ln.unit_cost * (100 - ln.discount) / 100
        rows.append(
            SupplierOrderLine(
                item_id=ln.item_id,
                code=product.code,
                name=product.name,
                vat_rate=product.vat,
                warehouse_id=ln.warehouse_id,
                quantity=ln.quantity,
                # With the decimals of their columns, so the same line sent again is the same.
                unit_cost=ln.unit_cost.quantize(Decimal("0.0001")),
                discount=ln.discount.quantize(CENT),
                net=net.quantize(CENT, ROUND_HALF_UP),
            )
        )
    return rows


def vat_by_rate(lines: Iterable[SupplierOrderLine]) -> list[tuple[Decimal, Decimal]]:
    """Rounded line by line, so each line and the total always agree."""
    amounts: dict[Decimal, Decimal] = defaultdict(Decimal)
    for ln in lines:
        amounts[ln.vat_rate] += (ln.net * ln.vat_rate / 100).quantize(CENT, ROUND_HALF_UP)
    return sorted(amounts.items())


def _set_lines(order: SupplierOrder, lines: list[SupplierOrderLine]) -> None:
    net = sum((ln.net for ln in lines), Decimal(0))
    vat = sum((amount for _, amount in vat_by_rate(lines)), Decimal(0))
    if net + vat <= 0:
        raise _bad("El total del pedido tiene que ser mayor que cero")
    order.lines = lines
    order.net, order.vat, order.total = net, vat, net + vat


def _bought(lines: Iterable[SupplierOrderLine]) -> list[tuple]:
    """What is approved of the lines, in no order. The warehouse is not: it doesn't change what is bought."""
    return sorted((ln.item_id, ln.quantity, ln.unit_cost, ln.discount) for ln in lines)


def _as_text(value: Any) -> Any:
    """A value of the order as its history keeps it."""
    if isinstance(value, list):
        return [
            {
                "code": ln.code,
                "warehouse_id": ln.warehouse_id,
                "quantity": ln.quantity,
                "unit_cost": str(ln.unit_cost),
                "discount": str(ln.discount),
                "vat_rate": str(ln.vat_rate),
            }
            for ln in value
        ]
    return value if value is None or isinstance(value, bool | int | str) else str(value)


def _changed(before: Any, after: Any) -> dict[str, Any]:
    return {"before": _as_text(before), "after": _as_text(after)}


def create(db: Session, data: OrderCreate, user_id: int) -> SupplierOrder:
    _check_company(db, data.company_id)
    _check_supplier(db, data.supplier_id)
    order = SupplierOrder(**data.model_dump(exclude={"lines", "exchange_rate"}), created_by_id=user_id)
    order.exchange_rate = _rate(db, data.currency, data.exchange_rate)
    _set_lines(order, _lines(db, data.lines))
    order.number = _number(db, data.company_id)
    db.add(order)
    db.flush()
    note(db, order, "creado", user_id, total=str(order.total), currency=order.currency)
    return order


def edit(db: Session, order_id: int, data: OrderUpdate, user_id: int) -> SupplierOrder:
    """A draft changes whole; an approved one, only its papers."""
    order = take(db, order_id)
    sent = {name: getattr(data, name) for name in data.model_fields_set}
    if order.status not in (DRAFT, APPROVED) or order.reception:
        raise _conflict(f"No se puede editar un pedido en estado '{order.status}'")
    if order.status == APPROVED and sent.keys() - EDITABLE_APPROVED:
        raise _conflict("El pedido ya está aprobado: para cambiar eso hay que corregirlo")

    if sent.get("company_id", order.company_id) != order.company_id:
        _check_company(db, sent["company_id"])
        sent["number"] = _number(db, sent["company_id"])  # each company counts its own
    if sent.get("supplier_id", order.supplier_id) != order.supplier_id:
        _check_supplier(db, sent["supplier_id"])
    currency = sent.get("currency", order.currency)
    if "exchange_rate" in sent or currency != order.currency:
        sent["exchange_rate"] = _rate(db, currency, sent.get("exchange_rate"))

    changes: dict[str, Any] = {}
    if "lines" in sent:
        lines = _lines(db, sent.pop("lines"), (ln.item_id for ln in order.lines))
        if _as_text(lines) != _as_text(order.lines):
            changes["lines"] = _changed(order.lines, lines)
            _set_lines(order, lines)
    for name, value in sent.items():
        before = getattr(order, name)
        if before != value:
            changes[name] = _changed(before, value)
            setattr(order, name, value)
    if changes:
        note(db, order, "editado", user_id, changes=changes)
    db.flush()
    return order


def move(
    db: Session, order_id: int, step: str, user_id: int, *, reason: str | None = None, payment_date: date | None = None
) -> SupplierOrder:
    """One of `STEPS`."""
    order = take(db, order_id)
    before, after, kind = STEPS[step]
    if order.status != before:
        raise _conflict(f"El pedido está en estado '{order.status}' y tendría que estar en '{before}'")
    order.status = after
    data = {"reason": reason} if reason else {}
    if step == "approve":
        order.approved_by_id = user_id
        if payment_date is not None:
            order.payment_date = payment_date
            data["payment_date"] = payment_date.isoformat()
    note(db, order, kind, user_id, **data)
    db.flush()
    return order


def set_rate(db: Session, order_id: int, rate: Decimal, reason: str, user_id: int) -> SupplierOrder:
    """Today's "Editar TC": the rate of an approved order in dollars, that may have been approved without one."""
    order = take(db, order_id)
    if order.currency != "USD":
        raise _bad("El tipo de cambio es solo para pedidos en dólares")
    if order.status != APPROVED:
        raise _conflict(f"No se puede cambiar el tipo de cambio de un pedido en estado '{order.status}'")
    if order.exchange_rate != rate:
        changes = {"exchange_rate": _changed(order.exchange_rate, rate)}
        note(db, order, "tc_manual_actualizado", user_id, reason=reason, changes=changes)
        order.exchange_rate = rate
    db.flush()
    return order


def cancel(db: Session, order_id: int, reason: str | None, user_id: int) -> SupplierOrder:
    order = take(db, order_id)
    if order.status not in CANCELLABLE:
        raise _conflict(f"No se puede cancelar un pedido en estado '{order.status}'")
    if order.status == APPROVED and not reason:
        raise _bad("Para cancelar un pedido aprobado hay que decir el motivo")
    _nothing_received(db, order)
    order.status = CANCELLED
    note(db, order, "cancelado", user_id, **({"reason": reason} if reason else {}))
    db.flush()
    return order


def correct(db: Session, order_id: int, data: OrderCorrect, user_id: int) -> SupplierOrder:
    """Cancels an approved order and makes another one with the changes. It is born approved only if what is bought and
    the total stay the same."""
    old = take(db, order_id)
    if old.status != APPROVED:
        raise _conflict(f"No se puede corregir un pedido en estado '{old.status}'")
    _nothing_received(db, old)
    sent = {name: getattr(data, name) for name in data.model_fields_set - {"reason", "lines"}}
    for name, what in (("currency", "la moneda"), ("supplier_id", "el proveedor"), ("company_id", "la empresa")):
        if sent.get(name, getattr(old, name)) != getattr(old, name):
            raise _bad(f"No se puede cambiar {what} al corregir un pedido. Cancelá el pedido y creá uno nuevo.")

    kept = {
        name: getattr(old, name)
        for name in ("company_id", "supplier_id", "currency", "exchange_rate", "payment_terms", "payment_date")
        + ("needs_pickup", "invoice_number", "invoice_documents", "order_documents", "notes")
    }
    new = SupplierOrder(**{**kept, **sent}, corrects_id=old.id, created_by_id=user_id)
    if data.lines is None:
        copied = ("item_id", "code", "name", "vat_rate", "warehouse_id", "quantity", "unit_cost", "discount", "net")
        lines = [SupplierOrderLine(**{name: getattr(ln, name) for name in copied}) for ln in old.lines]
    else:
        lines = _lines(db, data.lines, (ln.item_id for ln in old.lines))
    _set_lines(new, lines)

    changes = {name: _changed(kept[name], value) for name, value in sent.items() if kept[name] != value}
    if _as_text(old.lines) != _as_text(lines):
        changes["lines"] = _changed(old.lines, lines)
    same = new.total == old.total and _bought(lines) == _bought(old.lines)
    new.status = APPROVED if same else PENDING
    new.approved_by_id = old.approved_by_id if same else None
    new.number = _number(db, old.company_id)
    old.status = CANCELLED
    db.add(new)
    db.flush()
    supplier_order_attachments.copy(db, old, new)
    note(db, old, "cancelado_por_correccion", user_id, reason=data.reason, number=new.number)
    note(db, new, "creado_por_correccion_de", user_id, reason=data.reason, number=old.number, changes=changes)
    db.flush()
    return new


def put_on_account(db: Session, order_id: int, user_id: int) -> SupplierOrder:
    """Today's "Cuenta corriente": it can be received before it is paid. It makes no payment nor debt here. Also of one that
    arrived in part and whose payment was undone: that is how the rest of it can come."""
    order = take(db, order_id)
    if order.status != APPROVED:
        raise _conflict(f"Solo se puede marcar «cuenta corriente» un pedido aprobado, y está en '{order.status}'")
    if order.reception:
        raise _conflict(ALREADY_HERE)
    order.status = ON_ACCOUNT
    note(db, order, "cuenta_corriente_marcada", user_id)
    db.flush()
    return order


def take_off_account(db: Session, order_id: int, reason: str, user_id: int) -> SupplierOrder:
    order = take(db, order_id)
    if order.status != ON_ACCOUNT:
        raise _conflict(f"El pedido no está en cuenta corriente: está en '{order.status}'")
    _nothing_received(db, order)
    order.status = APPROVED
    note(db, order, "cuenta_corriente_revertida", user_id, reason=reason)
    db.flush()
    return order


def read(db: Session, order_id: int) -> SupplierOrder:
    order = db.get(SupplierOrder, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pedido no encontrado")
    return order


def _day(day: date) -> datetime:
    return datetime.combine(day, time.min, TZ_ARGENTINA)


def search(
    db: Session,
    *,
    state: str | None = None,
    exclude: str | None = None,
    company_id: int | None = None,
    supplier_id: int | None = None,
    created_by_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    number: str | None = None,
    product: str | None = None,
    invoice: str | None = None,
    supplier: str | None = None,
    company: str | None = None,
    also: Iterable[Any] = (),
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[SupplierOrder], int]:
    """The newest first, and how many there are in all. The days are Argentina's, both included. `also`: more
    conditions, as `supplier_order_reception.in_process`."""
    wanted = [
        column == value
        for column, value in (
            (SupplierOrder.status, state),
            (SupplierOrder.company_id, company_id),
            (SupplierOrder.supplier_id, supplier_id),
            (SupplierOrder.created_by_id, created_by_id),
        )
        if value is not None
    ]
    wanted.extend(also)
    if exclude:
        wanted.append(SupplierOrder.status != exclude)
    if date_from:
        wanted.append(SupplierOrder.created_at >= _day(date_from))
    if date_to:
        wanted.append(SupplierOrder.created_at < _day(date_to) + timedelta(days=1))

    def has(text: str, *columns: Any) -> Any:
        return or_(*(column.icontains(text.strip(), autoescape=True) for column in columns))

    if number and number.strip():
        wanted.append(has(number, SupplierOrder.number))
    if invoice and invoice.strip():
        wanted.append(has(invoice, SupplierOrder.invoice_number, SupplierOrder.invoice_documents))
    if product and product.strip():
        by_ean = select(TrialProduct.item_id).where(TrialProduct.ean == product.strip())
        by_text = has(product, SupplierOrderLine.code, SupplierOrderLine.name)
        wanted.append(SupplierOrder.lines.any(or_(by_text, SupplierOrderLine.item_id.in_(by_ean))))
    if supplier and supplier.strip():
        wanted.append(SupplierOrder.supplier.has(has(supplier, TrialSupplier.name)))
    if company and company.strip():
        wanted.append(SupplierOrder.company.has(has(company, Empresa.nombre)))
    total = db.scalar(select(func.count()).select_from(SupplierOrder).where(*wanted))
    rows = db.scalars(
        select(SupplierOrder)
        .options(
            joinedload(SupplierOrder.company), joinedload(SupplierOrder.supplier), joinedload(SupplierOrder.created_by)
        )
        .where(*wanted)
        .order_by(SupplierOrder.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total


def warehouse_names(db: Session, ids: set[int]) -> dict[int, str | None]:
    rows = db.execute(
        select(TbStorage.stor_id, TbStorage.stor_desc).where(
            TbStorage.comp_id == COMPANY_IN_GBP, TbStorage.stor_id.in_(ids)
        )
    )
    return {stor_id: name for stor_id, name in rows}


def options(db: Session) -> dict[str, list[tuple[int, str]]]:
    """(id, name) of what can be chosen, and of who made some order."""
    user = func.coalesce(func.nullif(Usuario.nombre, ""), Usuario.username)
    queries = {
        "companies": select(Empresa.id, Empresa.nombre)
        .where(Empresa.activo.is_(True))
        .order_by(Empresa.orden, Empresa.nombre),
        "suppliers": select(TrialSupplier.id, TrialSupplier.name)
        .where(TrialSupplier.active.is_(True))
        .order_by(TrialSupplier.name),
        "warehouses": select(TbStorage.stor_id, func.coalesce(TbStorage.stor_desc, ""))
        .where(TbStorage.comp_id == COMPANY_IN_GBP, TbStorage.stor_disabled.isnot(True))
        .order_by(TbStorage.stor_id),
        "creators": select(Usuario.id, user).where(Usuario.id.in_(select(SupplierOrder.created_by_id))).order_by(user),
    }
    return {name: [tuple(row) for row in db.execute(query)] for name, query in queries.items()}
