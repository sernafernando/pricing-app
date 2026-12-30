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

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.services.ventas_fuera_gbp import ml_reinvoices


def run(db: Session, since: date, until: date, apply: bool) -> list[str]:
    """One line per case. Without `apply` it stores nothing."""
    OP = VentaFueraOperacion
    ml_reinvoices.sync(db, since, until)
    operations = db.scalars(
        select(OP).where(OP.ml_reinvoice.is_not(None), OP.fecha.between(since, until)).order_by(OP.fecha, OP.id)
    ).all()
    lines = [
        f"operation {op.id}  {op.fecha}  {op.importe}  "
        + (f"doubtful: {op.ml_reinvoice['doubt']}, adds" if op.ml_reinvoice["doubt"] else "sure, ")
        + ("" if op.ml_reinvoice["doubt"] else "does not add" if op.counted_in_ml else "adds: its sale does not count")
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
