"""Load the Pricing products into Odoo, or see what a load would do (odoo-roadmap track C, P3).

    python -m app.scripts.odoo_productos --solo-datos            # Pricing only: counts and data problems
    python -m app.scripts.odoo_productos                         # dry run: also reads Odoo, writes nothing
    python -m app.scripts.odoo_productos --aplicar --limite 20   # sends 20 products
    python -m app.scripts.odoo_productos --aplicar               # sends the rest

`--limite 20` sends the 20 lowest item numbers (disabled ones show in Odoo only under "Archived"), but creates EVERY
category and brand.

Safe to stop and repeat: each batch is saved and a product is never created twice. A full `--aplicar` with no failures
turns on the `odoo.productos` worker, which keeps Odoo up to date from then on. When too many products vanished from
Odoo or lost their VAT at once it sends nothing, unless `--aceptar-cambios`. It needs the addon
`pricing_bridge_links` 18.0.1.4.0 in Odoo and the system operator in the group "Products / Create".
To turn the worker off: in `configuracion`, give the key `odoo.productos_sync` any value other than `activa`.
Exit code: 0 done, 1 something failed or could not start.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Sequence
from typing import Optional

from app.services.combos.componentes import CombosNoSincronizados
from app.services.odoo import productos
from app.services.odoo.rpc import OdooError, OdooNoConfigurado

MUESTRA = 20


def _imprimir(resumen: productos.Resumen, todos: bool) -> None:
    for clave, valor in resumen.contadores().items():
        print(f"{clave}: {valor}")
    por_motivo: dict[str, list[int]] = defaultdict(list)
    for item_id, motivo in [*resumen.observados.items(), *resumen.errores.items()]:
        por_motivo[motivo].append(item_id)
    for motivo, ids in sorted(por_motivo.items()):
        print(f"  {motivo}: {_lista(ids, todos)}")
    repetidos = sorted(resumen.ean_repetidos.items())
    for ean, ids in repetidos if todos else repetidos[:MUESTRA]:
        print(f"  EAN {ean}: {', '.join(map(str, ids))}")


def _lista(ids: Sequence[int], todos: bool) -> str:
    visibles = ids if todos else ids[:MUESTRA]
    resto = len(ids) - len(visibles)
    return ", ".join(map(str, visibles)) + (f" ... y {resto} más (--detalle)" if resto else "")


def _positivo(valor: str) -> int:
    numero = int(valor)
    if numero <= 0:
        raise argparse.ArgumentTypeError("tiene que ser mayor que cero")
    return numero


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Productos de Pricing a Odoo (sin --aplicar no escribe nada)")
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument("--aplicar", action="store_true", help="crea y actualiza en Odoo")
    modo.add_argument("--solo-datos", action="store_true", help="no llama a Odoo")
    parser.add_argument("--limite", type=_positivo, help="cantidad máxima de productos a enviar (con --aplicar)")
    parser.add_argument(
        "--aceptar-cambios",
        action="store_true",
        help="sigue aunque muchos productos falten en Odoo o hayan perdido el IVA (con --aplicar)",
    )
    parser.add_argument("--detalle", action="store_true", help="lista todos los productos con problemas")
    args = parser.parse_args(argv)
    if args.limite is not None and not args.aplicar:
        parser.error("--limite va con --aplicar")
    if args.aceptar_cambios and not args.aplicar:
        parser.error("--aceptar-cambios va con --aplicar")
    try:
        resumen = productos.ejecutar(
            aplicar=args.aplicar,
            limite=args.limite,
            solo_datos=args.solo_datos,
            aceptar_cambios=args.aceptar_cambios,
        )
    except productos.Interrumpida as exc:
        _imprimir(exc.resumen, args.detalle)
        print(f"INTERRUMPIDA: {exc}. Lo hecho quedó guardado; se puede volver a correr.")
        return 1
    except productos.CambioSospechoso as exc:
        print(f"NO SE ENVIÓ NADA: {exc}. Si es correcto, repetir con --aceptar-cambios.")
        return 1
    except (OdooNoConfigurado, CombosNoSincronizados, productos.OtraCorridaEnCurso, OdooError) as exc:
        print(f"NO SE PUDO: {type(exc).__name__}: {exc}")
        return 1
    _imprimir(resumen, args.detalle)
    return 1 if resumen.fallidos else 0


if __name__ == "__main__":
    raise SystemExit(main())
