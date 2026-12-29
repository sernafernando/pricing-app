"""What is owed of an order and which payment can be made. No Odoo here on purpose: Pricing's own tests cover it."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

CENT = Decimal("0.01")
DONE = "done"  # this very payment is already made
NEW = "new"


class Refused(Exception):
    """The reason, for the person who is paying."""


@dataclass(frozen=True)
class Bill:
    total: Decimal
    residual: Decimal  # what is left to pay of it


@dataclass(frozen=True)
class Payment:
    position: int  # the 1st, 2nd... of its order, the undone ones too
    journal_id: int
    amount: Decimal
    date: str
    undone: bool = False
    draft: bool = False  # somebody took it back to draft in Odoo
    loose: Decimal = Decimal(0)  # what is not matched with an invoice yet


def money(value: object) -> Decimal:
    """Odoo's floats, to the cent."""
    return Decimal(str(value)).quantize(CENT)


def owed(total: Decimal, bills: Iterable[Bill], payments: Iterable[Payment]) -> Decimal:
    """What is left to pay of an order: of its invoices, plus what was not invoiced yet, less the payments that are not
    matched with an invoice. A payment made by hand in Odoo on one of its invoices counts, through its residual."""
    bills = list(bills)
    not_invoiced = max(total - sum((b.total for b in bills), Decimal(0)), Decimal(0))
    loose = sum((p.loose for p in payments if not p.undone), Decimal(0))
    return sum((b.residual for b in bills), Decimal(0)) + not_invoiced - loose


def check_payment(asked: Payment, made: Sequence[Payment], left: Decimal) -> str:
    """`DONE` when this payment is already there, `NEW` when it can be made; `Refused` otherwise.

    The caller says which payment of the order it is, as it saw them. So a repeated call, after an answer that was lost,
    finds its own payment instead of making another one."""
    if any(p.draft for p in made):
        raise Refused("Un pago de esta compra está en borrador en Odoo. Primero hay que anularlo.")
    same = next((p for p in made if p.position == asked.position), None)
    if same is not None:
        if same.undone:
            raise Refused("Ese pago ya se anuló. Actualizá la página y cargalo de nuevo.")
        if (same.journal_id, same.amount, same.date) != (asked.journal_id, asked.amount, asked.date):
            raise Refused("Esta compra ya tiene otro pago cargado. Actualizá la página y revisalo.")
        return DONE
    if asked.position != max((p.position for p in made), default=0) + 1:
        raise Refused("Los pagos de esta compra cambiaron. Actualizá la página y revisalos.")
    if asked.amount <= 0:
        raise Refused("El importe tiene que ser mayor que cero.")
    if asked.amount > left:
        raise Refused(f"El pago es mayor que lo que falta pagar ({left}).")
    return NEW
