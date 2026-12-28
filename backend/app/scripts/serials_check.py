"""Where the units and the serials are not the same number (odoo-roadmap I, "The check"). Read only.

    python -m app.scripts.serials_check              # how many products differ, by depot
    python -m app.scripts.serials_check --detalle    # and which ones

Two lists. Pricing: purchase lines with more serials than units arrived; it must always be empty. GBP: products whose
stock is not its free serials there, read from our copy, which can be late: a list to look into, it corrects nothing.
Exit code: 0 nothing wrong in Pricing (GBP's differences don't count), 1 Pricing's list has rows or it could not run.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Sequence
from typing import Optional

from sqlalchemy import text

import app.models  # noqa: F401 - the foreign keys of `serial_units` need every table registered
from app.core.database import SessionLocal
from app.services import serial_units


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Compara unidades con series, sin cambiar nada")
    parser.add_argument("--detalle", action="store_true", help="lista cada producto con diferencia")
    args = parser.parse_args(argv)
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '50s'"))
        over = serial_units.lines_over(db)
        by_depot: dict[int, list[serial_units.Difference]] = defaultdict(list)
        for difference in serial_units.gbp_differences(db):
            by_depot[difference.stor_id].append(difference)

    print(f"Pricing, renglones con más series que unidades: {len(over)}")
    for row in over:
        print(f"  compra {row.line.pedido_id}, producto {row.item_id}: llegaron {row.arrived}, series {row.serials}")
    print("GBP (nuestra copia), productos con diferencia por depósito:")
    for stor_id, rows in sorted(by_depot.items()):
        spare = sum(row.serials > row.units for row in rows)
        print(f"  depósito {stor_id}: {spare} con series de más, {len(rows) - spare} con series de menos")
        for row in rows if args.detalle else ():
            print(f"    producto {row.item_id}: unidades {row.units}, series {row.serials}")
    return 1 if over else 0


if __name__ == "__main__":
    raise SystemExit(main())
