"""Turn on or off "Seriar productos" (`services/serial_loading`).

    python -m app.scripts.serials_switch                          # how it is; changes nothing
    python -m app.scripts.serials_switch --encender               # the purchases not controlled yet today
    python -m app.scripts.serials_switch --encender --desde 2027-01-10
    python -m app.scripts.serials_switch --apagar

Turned on, the purchases that were not controlled yet that day wait for their serials in Pricing, with everything that
came in them. The ones already controlled have theirs in GBP. Turned off, the serials loaded stay, and the
purchases that were waiting for theirs end as their count says; the units ticked on sales without an invoice are free. It writes nothing in GBP and needs no restart."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import date
from typing import Optional

from app.core.database import get_background_db
from app.services import recepcion_service, sale_units, serial_loading


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Encender o apagar la carga de series.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--encender", action="store_true", help="desde hoy, o desde el día de --desde")
    group.add_argument("--apagar", action="store_true", help="las series cargadas quedan")
    parser.add_argument("--desde", type=date.fromisoformat, help="AAAA-MM-DD, va con --encender")
    args = parser.parse_args(argv)
    if args.desde and not args.encender:
        parser.error("--desde va con --encender")
    with get_background_db() as db:
        if args.encender:
            serial_loading.turn_on(db, args.desde)
        elif args.apagar:
            recepcion_service.settle_without_serials(db, serial_loading.turn_off(db))
            if freed := sale_units.release_not_invoiced(db):
                print(f"Ventas sin facturar que tenían unidades pistoleadas, ahora libres: {freed}.")
        since = serial_loading.since(db)
    print(f"Seriar productos: ENCENDIDO desde el {since:%d/%m/%Y}." if since else "Seriar productos: APAGADO.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
