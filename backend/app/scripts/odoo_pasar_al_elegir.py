"""Turn on or off that what is chosen in a venta por fuera goes to Odoo by itself (`services/odoo/on_choice`).

    python -m app.scripts.odoo_pasar_al_elegir              # how it is, and how many wait; changes nothing
    python -m app.scripts.odoo_pasar_al_elegir --encender   # from now on it WRITES contacts and products in Odoo
    python -m app.scripts.odoo_pasar_al_elegir --apagar

Turning it on sends what waits, in seconds. The worker does not need a restart. It is not the full loads' switch."""

from __future__ import annotations

import argparse

from sqlalchemy import func, select

from app.core.database import get_background_db
from app.models.configuracion import Configuracion
from app.models.odoo_cliente import ODOO_PENDIENTE, OdooCliente
from app.models.odoo_producto import OdooProducto
from app.services.odoo import on_choice


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pasar a Odoo los clientes y productos que se eligen en una venta.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--encender", action="store_true", help="desde ahora escribe en Odoo")
    group.add_argument("--apagar", action="store_true", help="lo que se elige queda esperando")
    args = parser.parse_args(argv)
    with get_background_db() as db:
        if args.encender or args.apagar:
            db.merge(
                Configuracion(
                    clave=on_choice.SWITCH,
                    valor=on_choice.ON if args.encender else "apagada",
                    descripcion="Lo que se elige en una venta por fuera pasa solo a Odoo.",
                    tipo="string",
                )
            )
            db.flush()
        customers = db.scalar(
            select(func.count())
            .select_from(OdooCliente)
            .where(OdooCliente.odoo_estado == ODOO_PENDIENTE, OdooCliente.origen == "backfill")
        )
        products = db.scalar(
            select(func.count()).select_from(OdooProducto).where(OdooProducto.odoo_product_id.is_(None))
        )
        state = "ENCENDIDO" if on_choice.is_on(db) else "APAGADO"
    print(f"Pase a Odoo al elegir: {state}. Esperan {customers} clientes y {products} productos.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
