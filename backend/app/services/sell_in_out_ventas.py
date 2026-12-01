"""Sell out credited to each sale of a page, for the Ventas ML operations list (sell-in-sell-out T14, Costo SI
T3 D1).

D1 (owner L12): "el costo siso no existe, es costo SI y SO va en la venta, como ganancia adicional". The sale's frozen
cost is costo SI, which already holds what the sell in discounted, so no sell in is read: the sell out is a credit
added to profit, applied against the net without VAT (the allocator already wrote each row net of VAT).

Read only, from what the allocator wrote, for any channel (`venta_ref` is the channel's sale line):
- `sell_out_ars`: the sum of the sale's `sell_out_consumos` in ARS, converted per campaign like the
  sell-out screen (`resumen.monto_ars`). A USD row without its rate leaves it unknown (None), never a
  partial sum, and makes it `sell_out_estimado`, as does an `al_cobro` campaign whose rate is not set
  yet (`resumen.ars_estimado`).
- `sell_out_usd`: the part credited by USD campaigns, in USD as they wrote it (None when no USD campaign credited
  the sale): the screens show it next to the ARS, like a USD cost.
A sale without sell out rows is not in the result. One query for the whole page, whatever its size.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, Iterable, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.sell_out import SellOutCampana, SellOutConsumo
from app.services.sell_out import resumen


@dataclass(frozen=True)
class MontosVenta:
    sell_out_ars: Optional[Decimal] = None
    sell_out_estimado: Optional[bool] = None
    sell_out_usd: Optional[Decimal] = None


def _sell_out(db: Session, canal: str, refs: List[int]) -> Dict[int, tuple]:
    """`{venta_ref: (sell_out_ars, estimado, sell_out_usd)}`, from one row per sale and campaign."""
    t = SellOutConsumo
    rows = (
        db.query(
            t.venta_ref,
            SellOutCampana,
            func.sum(t.monto),
            func.sum(resumen.ARS_FILA),
            func.count() - func.count(t.tc_venta),
        )
        .join(SellOutCampana, SellOutCampana.id == t.campana_id)
        .filter(t.canal == canal, t.venta_ref.in_(refs))
        .group_by(t.venta_ref, SellOutCampana.id)
    )
    por_venta: Dict[int, List[tuple]] = defaultdict(list)
    for ref, campana, monto, monto_ars_fila, sin_tasa in rows:
        ars = resumen.monto_ars(campana, Decimal(monto), [monto_ars_fila], int(sin_tasa))
        usd = Decimal(monto) if campana.moneda == "USD" else None
        por_venta[int(ref)].append((ars, resumen.ars_estimado(campana), usd))
    salida = {}
    for ref, campanas in por_venta.items():
        montos = [ars for ars, _, _ in campanas]
        desconocido = any(ars is None for ars in montos)
        total = None if desconocido else sum(montos, Decimal(0))
        usds = [usd for _, _, usd in campanas if usd is not None]
        salida[ref] = (
            total,
            desconocido or any(estimado for _, estimado, _ in campanas),
            sum(usds, Decimal(0)) if usds else None,
        )
    return salida


def montos_por_venta(db: Session, canal: str, refs: Iterable[int]) -> Dict[int, MontosVenta]:
    """`{venta_ref: MontosVenta}` for the page's sales of `canal` that have sell out."""
    refs = sorted(set(refs))
    if not refs:
        return {}
    return {
        ref: MontosVenta(sell_out_ars=ars, sell_out_estimado=estimado, sell_out_usd=usd)
        for ref, (ars, estimado, usd) in _sell_out(db, canal, refs).items()
    }


def sumar(partes: Iterable[Optional[MontosVenta]]) -> Optional[MontosVenta]:
    """Several sales' amounts as one (an ML order's item rows, a pack's orders): a part without rows adds nothing;
    an unknown sell out (`sell_out_estimado` without an amount) makes the total unknown, never a partial sum; one
    estimated part makes it estimated. None when no part has any row."""
    partes = [p for p in partes if p is not None]
    if not partes:
        return None
    con_sell_out = [p for p in partes if p.sell_out_estimado is not None]
    sell_out_ars = None
    estimado = None
    usds = [p.sell_out_usd for p in partes if p.sell_out_usd is not None]
    if con_sell_out:
        estimado = any(p.sell_out_estimado for p in con_sell_out)
        if not any(p.sell_out_ars is None for p in con_sell_out):
            sell_out_ars = sum((p.sell_out_ars for p in con_sell_out), Decimal(0))
    return MontosVenta(
        sell_out_ars=sell_out_ars, sell_out_estimado=estimado, sell_out_usd=sum(usds, Decimal(0)) if usds else None
    )
