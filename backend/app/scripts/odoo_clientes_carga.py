"""Load every customer into Odoo, or see what a load would do (odoo-roadmap track C).

    python -m app.scripts.odoo_clientes_carga --solo-datos                    # Pricing only: counts and data problems
    python -m app.scripts.odoo_clientes_carga                                 # dry run: also reads Odoo, writes nothing
    python -m app.scripts.odoo_clientes_carga --aplicar --tanda 1 --limite 20 # the pilot: 20 customers
    python -m app.scripts.odoo_clientes_carga --aplicar --tanda 1             # the rest of that step
    python -m app.scripts.odoo_clientes_carga --corridas                      # the runs done, to undo one
    python -m app.scripts.odoo_clientes_carga --deshacer 2026-12-28T22:15:00.123456+00:00            # what it would undo
    python -m app.scripts.odoo_clientes_carga --deshacer 2026-12-28T22:15:00.123456+00:00 --aplicar  # undoes it

Steps (`--tanda`): 1 who bought por fuera, 2 the rest with an 11-digit document, 3 everybody else.

Only customer numbers, reasons and totals are printed, never names or documents. Safe to stop and repeat: each batch of
200 is saved and a customer is never created twice. A run of every step with nothing left turns on the
`odoo.clientes_carga` worker. When too many customers already in Odoo changed at once it sends nothing, unless
`--aceptar-cambios`. It needs the addon `pricing_bridge_links` 18.0.1.5.0, with the system operator in its group
"Pricing: load customers". To turn the worker off: in `configuracion`, give the key `odoo.clientes_carga` any value other
than `activa`. While a run is being undone, no sales should be loaded: a customer with a sale cannot be taken out, and
the batch it is in stops half way. Exit code: 0 done, 1 something failed or could not start.
"""

from __future__ import annotations

import argparse
import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Optional

from app.core.database import get_background_db
from app.services.odoo import clientes_carga as load
from app.services.odoo.rpc import OdooError, OdooNoConfigurado
from app.workers.handlers.odoo_sync import _descripcion_error

SAMPLE = 20
REASONS = {
    "no_name": "sin nombre",
    "no_document": "sin documento",
    "bad_document": "documento mal",
    "no_condition": "sin condición de IVA que se pueda facturar",
    "needs_cuit": "su condición de IVA necesita CUIT y tiene DNI",
}


def _list(ids: Sequence[int], everything: bool) -> str:
    shown = ids if everything else ids[:SAMPLE]
    rest = len(ids) - len(shown)
    return ", ".join(map(str, shown)) + (f" ... y {rest} más (--detalle)" if rest else "")


def _print(summary: load.Summary, everything: bool) -> None:
    for name, value in summary.counts().items():
        print(f"{name}: {value}")
    by_reason: dict[str, list[int]] = defaultdict(list)
    for number, reason in summary.blocked.items():
        by_reason[f"no se le puede facturar, {REASONS[reason]}"].append(number)
    for number, error in summary.refused.items():
        by_reason[f"Odoo no lo aceptó, {error}"].append(number)
    if summary.waiting:
        by_reason["tienen un alta sin confirmar en GBP, van solos cuando se resuelva"] = sorted(summary.waiting)
    if summary.of_a_person:
        by_reason["van solos, con la clave de quien los creó en Pricing"] = sorted(summary.of_a_person)
    if summary.kept_email:
        reason = "su email en Odoo quedó como estaba, el contacto tiene un usuario de Odoo, lo cambia un administrador en Odoo"
        by_reason[reason] = sorted(summary.kept_email)
    for reason, ids in sorted(by_reason.items()):
        print(f"  {reason}: {_list(ids, everything)}")
    for number, contact in sorted(summary.held.items()):
        print(f"  el cliente {number} ya está en Odoo sin su número: contacto {contact}, hay que vincularlo a mano")
    repeated = sorted(summary.repeated.values())
    for ids in repeated if everything else repeated[:SAMPLE]:
        print(f"  mismo documento: {', '.join(map(str, ids))}")


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("tiene que ser mayor que cero")
    return number


def _moment(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise argparse.ArgumentTypeError("copiala entera de --corridas")
    return moment


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Clientes de Pricing a Odoo (sin --aplicar no escribe nada)")
    parser.add_argument("--aplicar", action="store_true", help="escribe en Odoo y en Pricing")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--solo-datos", action="store_true", help="no llama a Odoo")
    mode.add_argument("--corridas", action="store_true", help="lista las corridas hechas")
    mode.add_argument("--deshacer", type=_moment, metavar="CORRIDA", help="deshace esa corrida (con --aplicar)")
    parser.add_argument("--tanda", type=int, choices=[int(s) for s in load.Step], help="solo esos clientes")
    parser.add_argument("--limite", type=_positive, help="cantidad máxima de clientes a enviar (con --aplicar)")
    parser.add_argument("--verificar", action="store_true", help="pregunta a Odoo si sigue teniendo los ya enviados")
    parser.add_argument("--aceptar-cambios", action="store_true", help="sigue aunque cambien muchos (con --aplicar)")
    parser.add_argument("--detalle", action="store_true", help="lista todos los clientes con problemas")
    args = parser.parse_args(argv)
    if args.aplicar and (args.solo_datos or args.corridas):
        parser.error("--aplicar no va con --solo-datos ni con --corridas")
    if (args.limite is not None or args.aceptar_cambios) and not args.aplicar:
        parser.error("--limite y --aceptar-cambios van con --aplicar")
    if args.corridas:
        with get_background_db() as db:
            for started, linked, created in load.load_runs(db):
                print(f"{started.isoformat()}: {linked} clientes, {created} contactos creados")
        return 0
    began = time.monotonic()
    try:
        if args.deshacer:
            for name, value in load.undo(args.deshacer, apply=args.aplicar).items():
                print(f"{name}: {value}")
            return 0
        summary = load.run(
            apply=args.aplicar,
            step=load.Step(args.tanda) if args.tanda else None,
            limit=args.limite,
            only_data=args.solo_datos,
            verify=args.verificar,
            accept_changes=args.aceptar_cambios,
        )
    except load.Interrupted as exc:
        _print(exc.summary, args.detalle)
        print(f"INTERRUMPIDA: {exc}. Lo hecho quedó guardado; se puede volver a correr.")
        return 1
    except load.SuspiciousChange as exc:
        print(f"NO SE ENVIÓ NADA: {exc}. Si es correcto, repetir con --aceptar-cambios.")
        return 1
    except OdooError as exc:
        print(f"NO SE PUDO: {_descripcion_error(exc)}")
        return 1
    except (OdooNoConfigurado, load.AnotherRun) as exc:
        print(f"NO SE PUDO: {type(exc).__name__}: {exc}")
        return 1
    _print(summary, args.detalle)
    print(f"segundos: {time.monotonic() - began:.1f}")
    return 1 if summary.refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
