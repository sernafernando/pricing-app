"""Turn on or off "Seriar productos" (`services/serial_loading`).

    python -m app.scripts.serials_switch                          # how it is; changes nothing
    python -m app.scripts.serials_switch --encender               # the purchases not controlled yet today
    python -m app.scripts.serials_switch --encender --desde 2027-01-10
    python -m app.scripts.serials_switch --encender --solo-prueba # only the purchases and sales of trial products
    python -m app.scripts.serials_switch --apagar

Turned on, the purchases that were not controlled yet that day wait for their serials in Pricing, with everything that
came in them. The ones already controlled have theirs in GBP. Turned off, the serials loaded stay, and the
purchases that were waiting for theirs end as their count says; the units ticked on sales without an invoice are free. It writes nothing in GBP and needs no restart.

Before `--solo-prueba`, every process has to run a version that knows it: an older one fails when it reads the switch, in
the reception and the invoices of real products too. So, before going back to an older version: `--apagar`."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import date
from typing import Optional

from app.core.database import get_background_db
from app.services import recepcion_service, sale_units, serial_loading, supplier_order_reception
from app.services.serial_units import NewOrder


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Encender o apagar la carga de series.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--encender", action="store_true", help="desde hoy, o desde el día de --desde")
    group.add_argument("--apagar", action="store_true", help="las series cargadas quedan")
    parser.add_argument("--desde", type=date.fromisoformat, help="AAAA-MM-DD, va con --encender")
    parser.add_argument("--solo-prueba", action="store_true", help="solo los productos de prueba, va con --encender")
    args = parser.parse_args(argv)
    if args.desde and not args.encender:
        parser.error("--desde va con --encender")
    if args.solo_prueba and not args.encender:
        parser.error("--solo-prueba va con --encender")
    with get_background_db() as db:
        if args.encender:
            try:
                serial_loading.turn_on(db, args.desde, only_trial=args.solo_prueba)
            except serial_loading.OtherWay:
                parser.error("ya está encendido de la otra manera: primero --apagar")
        elif args.apagar:
            waiting = serial_loading.turn_off(db)
            recepcion_service.settle_without_serials(db, [one for one in waiting if not isinstance(one, NewOrder)])
            for one in waiting:
                if isinstance(one, NewOrder):
                    supplier_order_reception.settle_without_serials(db, one.id)
            if freed := sale_units.release_not_invoiced(db):
                print(f"Ventas sin facturar que tenían unidades pistoleadas, ahora libres: {freed}.")
        on = serial_loading.switch(db)
    if on is None:
        print("Seriar productos: APAGADO.")
    else:
        what = "ENCENDIDO SOLO PARA LOS PRODUCTOS DE PRUEBA" if on.only_trial else "ENCENDIDO"
        print(f"Seriar productos: {what} desde el {on.since:%d/%m/%Y}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
