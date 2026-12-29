"""Where the units and the serials are not the same number (odoo-roadmap I, "The check"). Read only.

    python -m app.scripts.serials_check              # how many products differ, by depot
    python -m app.scripts.serials_check --detalle    # and which ones

Two lists. Pricing: purchase lines with more serials than units arrived; it must always be empty. GBP: products whose
stock is not its free serials there, read from our copy, which can be late: a list to look into, it corrects nothing.
Exit code: 0 nothing wrong in Pricing (GBP's differences, or not being able to read them, don't count), 1 Pricing's
list has rows or could not be read.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Sequence
from typing import Optional

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import app.models  # noqa: F401 - the foreign keys of `serial_units` need every table registered
from app.core.database import SessionLocal
from app.services import serial_units


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Compara unidades con series, sin cambiar nada")
    parser.add_argument("--detalle", action="store_true", help="lista cada producto con diferencia")
    args = parser.parse_args(argv)
    with SessionLocal() as db:
        _read_only(db)
        over = serial_units.lines_over(db)
        print(f"Pricing, renglones con más series que unidades: {len(over)}")
        for row in over:
            line = row.line
            print(
                f"  compra {line.purchase and serial_units.name_of(line.purchase) or 'borrada'}, producto {line.item_id}: llegaron {row.arrived}, "
                f"series {row.serials}"
            )
        try:
            db.rollback()
            _read_only(db)
            _print_gbp(serial_units.gbp_differences(db), args.detalle)
        except DBAPIError as exc:
            print(f"GBP: no se pudo leer ({type(exc.orig).__name__})")
    return 1 if over else 0


def _read_only(db: Session) -> None:
    db.execute(text("SET TRANSACTION READ ONLY"))
    db.execute(text("SET LOCAL statement_timeout = '50s'"))


def _print_gbp(differences: list[serial_units.Difference], detail: bool) -> None:
    by_depot: dict[int, list[serial_units.Difference]] = defaultdict(list)
    for difference in differences:
        by_depot[difference.stor_id].append(difference)
    print("GBP (nuestra copia), productos con diferencia por depósito:")
    for stor_id, rows in sorted(by_depot.items()):
        spare = sum(row.serials > row.units for row in rows)
        print(f"  depósito {stor_id}: {spare} con series de más, {len(rows) - spare} con series de menos")
        for row in rows if detail else ():
            print(f"    producto {row.item_id}: unidades {row.units}, series {row.serials}")


if __name__ == "__main__":
    raise SystemExit(main())
