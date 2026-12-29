"""Turn on or off that the trial products (`services/trial_products`) go to Odoo.

    python -m app.scripts.odoo_trial_products              # how it is; changes nothing
    python -m app.scripts.odoo_trial_products --encender   # from now on the loads WRITE them in Odoo
    python -m app.scripts.odoo_trial_products --apagar

Off until the owner says yes: a product has no undo in Odoo. Turned on, the periodic load (`odoo.productos`, every 30
minutes) creates all of them, and the one chosen in a sale goes at once if `odoo.on_choice` is on too. Turning it off
does not take out the ones that are there. The worker does not need a restart."""

from __future__ import annotations

import argparse

from app.core.database import get_background_db
from app.models.configuracion import Configuracion
from app.services import trial_products


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pasar a Odoo los productos de prueba.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--encender", action="store_true", help="desde ahora se escriben en Odoo")
    group.add_argument("--apagar", action="store_true", help="no se escriben más; los que ya están quedan")
    args = parser.parse_args(argv)
    with get_background_db() as db:
        if args.encender or args.apagar:
            db.merge(
                Configuracion(
                    clave=trial_products.ODOO_SWITCH,
                    valor=trial_products.ODOO_ON if args.encender else "apagada",
                    descripcion="Los productos de prueba se pasan a Odoo.",
                    tipo="string",
                )
            )
            db.flush()
        state = "ENCENDIDO" if trial_products.goes_to_odoo(db) else "APAGADO"
    print(f"Pase de los productos de prueba a Odoo: {state}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
