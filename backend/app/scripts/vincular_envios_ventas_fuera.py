"""Fill the shipping cost of the ventas por fuera since October 2026 (owner 28/12), once, after the deploy.

By default this only REPORTS (dry run): how many sales get a real shipping cost, how much, and each month's Total Gauss
and markup before and after, and the shipping lines typed by hand with a cost of their own, left out. `--aplicar` writes `ventas_fuera_envios` in one transaction. From then on the worker keeps
it up to date (`ventas_fuera.envios`), so a second run finds nothing to do.

    python -m app.scripts.vincular_envios_ventas_fuera
    python -m app.scripts.vincular_envios_ventas_fuera --aplicar

Undo: back up the table before (`pg_dump -t ventas_fuera_envios`) and restore it, or delete its 'seguro' and 'probable'
rows; the worker then ties again only the last days.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.services import costo_d
from app.services.ventas_fuera_gbp import vigencia
from app.services.ventas_fuera_pdf import envios_vinculados as ev
from app.services.ventas_fuera_pdf.listado import Filtros, listar
from app.workers.scheduling import ARGENTINA_TZ


def _pct(total_gauss: Decimal, costo: Decimal) -> str:
    return f"{total_gauss / costo * 100:.2f}%" if costo else "-"


def _simbolicos(db: Session, plan: ev.Plan) -> dict[date, tuple[Decimal, Decimal]]:
    """By month, what else changes on the shipping lines that start (or stop) taking the real cost: the
    symbolic cost they lose, and the charge of the ones at $ 0, which Total Gauss left out for having no cost."""
    factores = costo_d.Factores(db)
    por_mes: dict[date, tuple[Decimal, Decimal]] = defaultdict(lambda: (Decimal("0"), Decimal("0")))
    for ct, factura in plan.facturas.items():
        signo = (plan.despues[ct] > 0) - (plan.antes[ct] > 0)
        if factura.en_linea is None or factura.cobra_envio or not signo:
            continue
        simbolico, precio = factura.en_linea
        mes = factura.fecha.replace(day=1)
        costo, cargo = por_mes[mes]
        por_mes[mes] = (
            costo + signo * simbolico * factores.factor(factura.fecha),
            cargo + (0 if simbolico else signo * precio),
        )
    return por_mes


def resumen(db: Session, plan: ev.Plan, hoy: date) -> str:
    """The impact, read before anything is written."""
    por_mes: dict[date, Decimal] = defaultdict(Decimal)
    ventas: dict[date, set[int]] = defaultdict(set)
    con_cobro, sin_costo, probables, quitados = set(), 0, 0, 0
    for cambio in plan.cambios:
        factura = plan.facturas.get(cambio.ct)
        if cambio.despues is not None and cambio.despues[0] == ev.PROBABLE:
            probables += 1
        elif factura is None or cambio.despues is None or cambio.suma < 0:
            quitados += 1
        elif factura.cobra_envio:
            con_cobro.add(cambio.ct)
        elif not cambio.suma:
            sin_costo += 1
        else:
            ventas[factura.fecha.replace(day=1)].add(cambio.ct)
        if factura is not None and not factura.cobra_envio:
            # What is taken from one invoice too, or a shipment that moves to another would count twice.
            por_mes[factura.fecha.replace(day=1)] += cambio.suma
    en_linea = [ct for ct, f in plan.facturas.items() if f.en_linea and not f.cobra_envio and plan.despues[ct] > 0]
    real = sum((plan.despues[ct] for ct in en_linea), Decimal("0"))
    simbolico = sum((plan.facturas[ct].en_linea[0] for ct in en_linea), Decimal("0"))
    propios = ev.con_costo_propio(db)
    simbolicos = _simbolicos(db, plan)
    lineas = [
        f"facturas por fuera desde {vigencia.VIVO_DESDE}: {len(plan.facturas)}",
        f"reciben costo de envio real: {sum(len(v) for v in ventas.values())} ventas, "
        f"$ {sum(por_mes.values(), Decimal('0')):,.2f}",
        f"en su linea de envio, a mano o de catalogo (nuevas y ya atadas): {len(en_linea)} ventas, "
        f"$ {real:,.2f} en lugar de $ {simbolico:,.2f}",
        f"con un costo propio en la linea escrita a mano (quedan afuera): {len(propios)}",
        *(
            f"  Fc {p.letra} {p.punto_venta}-{p.numero}: {p.articulo}, {p.moneda} {p.precio_costo:,.2f}"
            for p in propios
        ),
        f"ya cobran envio (no cambian): {len(con_cobro)}",
        f"envio atado sin costo real todavia: {sin_costo}",
        f"por confirmar: {probables}",
        f"vinculos que se quitan o bajan de costo: {quitados}",
        "mes      ventas        costo envio   Total Gauss antes -> despues            markup antes -> despues",
    ]
    for mes in sorted(m for m in por_mes if por_mes[m] or ventas[m]):
        fin = min((mes + timedelta(days=31)).replace(day=1) - timedelta(days=1), hoy)
        totales = listar(db, Filtros(desde=mes, hasta=fin, page_size=1), True).totales
        tg, costo, suma = Decimal(str(totales["total_gauss"])), Decimal(str(totales["costo"])), por_mes[mes]
        quitado, cargo = simbolicos[mes]
        tg_despues, costo_despues = tg - suma + quitado + cargo, costo + suma - quitado
        lineas.append(
            f"{mes:%Y-%m}  {len(ventas[mes]):>6} {suma:>18,.2f}   {tg:,.2f} -> {tg_despues:,.2f}   "
            f"{_pct(tg, costo)} -> {_pct(tg_despues, costo_despues)}"
        )
    return "\n".join(lineas)


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--aplicar", action="store_true", help="write the ties (default: dry run)")
    args = parser.parse_args(argv)
    hoy = datetime.now(ARGENTINA_TZ).date()
    with SessionLocal() as db:
        if vigencia.gbp_desde(db) is None:
            parser.error("ventas por fuera do not come from GBP yet: there is no order to tie")
        print(resumen(db, ev.planificar(db, hoy, todo=True), hoy))
        if not args.aplicar:
            print("dry run: nothing written")
            return
        plan = ev.sincronizar(db, hoy, todo=True)
        db.commit()
        print(f"written: {len(plan.cambios)} ties")


if __name__ == "__main__":
    main()
