"""Recompute the Precio Costo of the PDF lines already loaded from the ERP cost list (vpf-costo-d-erp, owner L3).

Lines loaded before vpf-costo-d-erp keep the PDF's "Precio Costo" (that is why their Costo D was ~7% too high).
By default this only REPORTS what would change (dry run). `--aplicar` writes `ventas_fuera_operacion_lineas.precio_costo`
of those lines in one transaction (lines with a manual cost are skipped, the lines are locked), after saving exactly
the lines it writes (`id`, previous `precio_costo`) to `--backup`, a NEW file (an existing one is never overwritten;
if the backup fails nothing is written); the existing trigger queues each line in `sell_dirty`, so offsets and sell in /
sell out are recomputed. Owner L3: "ask me with the impact before doing it".

    python -m app.scripts.recostear_ventas_fuera_erp [--desde 2026-11-01] [--hasta 2026-11-30]
    python -m app.scripts.recostear_ventas_fuera_erp --aplicar --backup /root/backup_vpf_costo.json
    python -m app.scripts.recostear_ventas_fuera_erp --descuentos [--aplicar --backup ...]
    python -m app.scripts.recostear_ventas_fuera_erp --envios [--desde ...] [--aplicar --backup ...]
    python -m app.scripts.recostear_ventas_fuera_erp --restaurar /root/backup_vpf_costo.json

`--envios` recomputes the Tienda Nube shipping lines (2953, 460) instead: each document's shipment cost from the TN
shipping resolver (real Flex label, real EnvioPack charge or an estimate from earlier shipments to the same place), on
one shipping line, as is (no Costo D factor); 0 = unknown (`envios.costear_envios`). It recomputes every shipping line
in range and reports / writes only those that change, so it can run again at any time: an estimate becomes the real
cost once the Flex label shows up. The ERP recompute (default) never touches the shipping lines.

`--descuentos` narrows it to the lines of the Tienda Nube discount items, payment and coupon (`ventas.DESCUENTOS_SIN_COSTO`),
which have no product cost: a line loaded before the rule still stores GBP's placeholder list cost, NEGATIVE on a -1
discount (owner 09/12: "no tiene costo técnicamente, lo que hace es bajar el valor de la factura"). It also prints the
change per item.

Undo: `--restaurar <backup>` sets each backed-up line's `precio_costo` back in one transaction (`costo_erp.restaurar`;
nothing is written if a backed-up line no longer exists); the trigger requeues the derived metrics again.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

from app.core.database import SessionLocal
from app.services.ventas_fuera_pdf.costo_erp import Recosteo, recostear, restaurar
from app.services.ventas_fuera_pdf.envios import costear_envios
from app.services import costo_d
from app.services.ventas_fuera_pdf.ventas import DESCUENTOS_SIN_COSTO


def resumen(cambios: list[Recosteo], factores: costo_d.Factores) -> str:
    """The impact table: lines, Costo D before / after (each line at its date's factor), lines whose margin is
    negative before / after."""
    f = {id(c): factores.factor(c.fecha) for c in cambios}
    antes = sum((c.antes * f[id(c)] for c in cambios), Decimal("0"))
    despues = sum((c.despues * f[id(c)] for c in cambios), Decimal("0"))
    negativos_antes = sum(1 for c in cambios if c.antes > 0 and c.precio < c.antes * f[id(c)])
    negativos_despues = sum(1 for c in cambios if c.despues > 0 and c.precio < c.despues * f[id(c)])
    return "\n".join(
        [
            f"lineas que cambian: {len(cambios)} (con producto, se encolan en sell_dirty: "
            f"{sum(1 for c in cambios if c.item_id is not None)})",
            f"Costo D: {antes:,.2f} -> {despues:,.2f} ({despues - antes:+,.2f})",
            f"lineas con margen negativo: {negativos_antes} -> {negativos_despues}",
        ]
    )


def resumen_envios(cambios: list[Recosteo]) -> str:
    """`--envios`: the changed shipping lines, their cost before -> after as is (the carrier's charge, no Costo D
    factor) and how many end with an unknown cost (0)."""
    antes = sum((c.antes for c in cambios), Decimal("0"))
    despues = sum((c.despues for c in cambios), Decimal("0"))
    return "\n".join(
        [
            f"lineas de envio que cambian: {len(cambios)}",
            f"costo de envio: {antes:,.2f} -> {despues:,.2f} ({despues - antes:+,.2f})",
            f"quedan sin costo (desconocido, 0): {sum(1 for c in cambios if c.despues == 0)}",
        ]
    )


def por_item(cambios: list[Recosteo]) -> list[str]:
    """One line per product: how many lines change and their summed Precio Costo before -> after."""
    items: dict[Optional[int], list[Recosteo]] = {}
    for cambio in cambios:
        items.setdefault(cambio.item_id, []).append(cambio)
    centavo = Decimal("0.01")
    return [
        f"item {item_id}: {len(lista)} lineas, precio_costo "
        f"{sum((c.antes for c in lista), Decimal('0')).quantize(centavo)} -> "
        f"{sum((c.despues for c in lista), Decimal('0')).quantize(centavo)}"
        for item_id, lista in sorted(items.items(), key=lambda par: (par[0] is None, par[0] or 0))
    ]


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde", type=date.fromisoformat)
    parser.add_argument("--hasta", type=date.fromisoformat)
    parser.add_argument("--aplicar", action="store_true", help="write the changes (default: dry run)")
    parser.add_argument(
        "--descuentos", action="store_true", help="only the Tienda Nube discount lines (payment and coupon): no cost"
    )
    parser.add_argument(
        "--envios",
        action="store_true",
        help="only the Tienda Nube shipping lines (2953, 460): their shipment's carrier cost, real or estimated",
    )
    parser.add_argument("--restaurar", type=Path, help="undo: write back the previous cost of a --backup file")
    parser.add_argument(
        "--backup", type=Path, help="JSON file for the changed lines' previous cost (required with --aplicar)"
    )
    args = parser.parse_args(argv)
    if args.restaurar is not None:
        if args.aplicar or args.descuentos or args.envios or args.desde or args.hasta or args.backup:
            parser.error("--restaurar takes no other option")
        filas = json.loads(args.restaurar.read_text())
        with SessionLocal() as db:
            print(f"restored: {restaurar(db, filas)} lines from {args.restaurar}")
        return
    if args.envios and args.descuentos:
        parser.error("--envios and --descuentos are separate runs")
    if args.aplicar and args.backup is None:
        parser.error("--aplicar requires --backup")
    if args.aplicar and args.backup.exists():
        parser.error(f"--backup {args.backup} already exists; it is never overwritten")

    def respaldo(cambios: list[Recosteo]) -> None:
        with args.backup.open("x") as archivo:
            json.dump([{"id": c.linea_id, "precio_costo": str(c.antes)} for c in cambios], archivo, indent=1)

    if args.envios:
        with SessionLocal() as db:
            cambios = costear_envios(db, desde=args.desde, hasta=args.hasta, aplicar=args.aplicar, respaldo=respaldo)
            print(resumen_envios(cambios))
            print(
                f"written: {len(cambios)} lines; backup {args.backup}" if args.aplicar else "dry run: nothing written"
            )
        return

    with SessionLocal() as db:
        filtro = {"items": list(DESCUENTOS_SIN_COSTO)} if args.descuentos else {}
        if not args.aplicar:
            cambios = recostear(db, args.desde, args.hasta, **filtro)
            print(resumen(cambios, costo_d.Factores(db)))
            if args.descuentos:
                print("\n".join(por_item(cambios)))
            print("dry run: nothing written")
            return
        aplicados = recostear(db, args.desde, args.hasta, aplicar=True, respaldo=respaldo, **filtro)
        print(resumen(aplicados, costo_d.Factores(db)))
        if args.descuentos:
            print("\n".join(por_item(aplicados)))
        print(f"written: {len(aplicados)} lines; backup {args.backup}")


if __name__ == "__main__":
    main()
