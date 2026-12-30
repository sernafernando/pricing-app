"""Marks the por fuera invoices already loaded that repeat a Mercado Libre sale (`ventas_fuera_gbp.ml_reinvoices`). The
live load only looks for them among its last days; run this once for the previous ones.

    python -m app.scripts.link_ml_reinvoices --since 2026-10-01            # only shows them
    python -m app.scripts.link_ml_reinvoices --since 2026-10-01 --apply    # stores them

Prints operation numbers, dates and amounts, never a customer.
"""

from __future__ import annotations

import argparse
from datetime import date
from typing import Optional, Sequence

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.services.ventas_fuera_gbp import ml_reinvoices
from app.services.ventas_fuera_gbp.operaciones import bloquear


def _outcome(op: VentaFueraOperacion) -> str:
    if not op.ml_reinvoice:
        return "no longer a case: adds"
    if op.ml_reinvoice["doubt"]:
        return f"doubtful ({op.ml_reinvoice['doubt']}): adds"
    return "sure: does not add" if op.counted_in_ml else "sure, but its sale does not count: adds"


def run(db: Session, since: date, until: date, apply: bool) -> list[str]:
    """One line per case of the range, and per operation of any date that changes. Without `apply` it stores nothing."""
    OP = VentaFueraOperacion
    bloquear(db)  # never at once with the live load
    changed = set(ml_reinvoices.sync(db, since, until))
    operations = db.scalars(
        select(OP)
        .where(or_(OP.id.in_(changed), and_(OP.ml_reinvoice.is_not(None), OP.fecha.between(since, until))))
        .order_by(OP.fecha, OP.id)
    ).all()
    lines = [
        f"operation {op.id}  {op.fecha}  {op.importe}  {_outcome(op)}{'' if op.id in changed else '  (as it was)'}"
        for op in operations
    ]
    if apply:
        db.commit()
    else:
        db.rollback()
    return lines


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", type=date.fromisoformat, required=True)
    parser.add_argument("--until", type=date.fromisoformat, default=date.today())
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    with SessionLocal() as db:
        lines = run(db, args.since, args.until, args.apply)
    print("\n".join(lines) or "none")
    print("stored" if args.apply else "nothing stored: add --apply")


if __name__ == "__main__":
    main()
