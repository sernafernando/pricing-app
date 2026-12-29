"""Turn on or off "Seriar productos" (`services/serial_loading`).

    python -m app.scripts.serials_switch                          # how it is; changes nothing
    python -m app.scripts.serials_switch --encender               # the purchases not controlled yet today
    python -m app.scripts.serials_switch --encender --desde 2027-01-10
    python -m app.scripts.serials_switch --apagar

Turned on, the purchases that were not controlled yet that day wait for their serials in Pricing, with everything that
came in them. The ones already controlled have theirs in GBP. Turned off, the serials loaded stay. It writes nothing in GBP and needs no restart."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

from app.core.constants import BUSINESS_TIMEZONE
from app.core.database import get_background_db
from app.models.configuracion import Configuracion
from app.services import serial_loading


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
        if args.encender or args.apagar:
            # Already on: its day stays, or the purchases being loaded would leave the screen.
            day = args.desde or serial_loading.since(db) or datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()
            db.merge(
                Configuracion(
                    clave=serial_loading.SINCE,
                    valor=day.isoformat() if args.encender else "",
                    descripcion="Seriar productos: desde qué día se cargan series en Pricing. Vacío = apagado.",
                    tipo="string",
                )
            )
            db.flush()
        since = serial_loading.since(db)
    print(f"Seriar productos: ENCENDIDO desde el {since:%d/%m/%Y}." if since else "Seriar productos: APAGADO.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
