"""What a refund gave back, read from the amount (gauss-devoluciones).

ML never lowers an item's `quantity` on a refund: only the payment's
`transaction_amount_refunded` says something came back. This module reads that
amount against the order's lines ONCE, and every consumer uses the same
reading, so they can never disagree:

- `iva.descomponer_neto`: the refund as negative components at the refunded
  product's rate (and the buyer's shipping given back at 21%);
- `deducciones.CostoMercaderiaDeduccion` and `compute.costo_tp_by_order`: the
  cost of the units the customer KEPT (owner, 2026-12-21: "las que se quedó
  el cliente");
- the "% de varios" base, through `iva` (units that came back leave the base; a money-only refund keeps it).

How the amount is read:

- Refund >= every line: everything came back, every unit, each line at its own
  rate; the excess is the buyer's shipping (capped at what the payments
  carried).
- Partial refund: `n` units of one line, plus at most the buyer's shipping.
  When every such reading agrees on ONE rate and ONE goods amount, that is the
  refund. The units are known only when ONE line explains it; several lines
  at the same rate still identify the rate but not whose units came back.
- No such reading: money given back (a discount after the sale); no unit came
  back, the customer kept everything. With one rate across the lines the whole
  refund goes at that rate; with several rates the refund is unidentified.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrderItemOps
from app.models.ml_payments import MlPaymentOps
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.ml_ventas_desglose.envio_comprador import envio_comprador_de_pago
from app.services.ml_ventas_desglose.pagos_cubiertos import como_quedaron

# An order line: (item_id, variation_id).
LineKey = Tuple[str, Optional[int]]


@dataclass(frozen=True)
class LineaVenta:
    key: LineKey
    precio_unitario: Decimal
    quantity: int
    alicuota: Decimal
    bruto: Decimal


@dataclass(frozen=True)
class LecturaDevolucion:
    # (gross goods given back, its IVA rate), positive amounts.
    ventas: List[Tuple[Decimal, Decimal]]
    # Buyer shipping given back, positive, at ML's 21%.
    envio: Decimal
    # Units that came back per line; `None` = the rate is known but not whose
    # units came back (several lines at the same rate explain the amount).
    unidades: Optional[Dict[LineKey, int]]


def leer_devolucion(
    reembolsado: Decimal, lineas: Sequence[LineaVenta], envio_del_pago: Decimal
) -> Optional[LecturaDevolucion]:
    """The reading described in the module docstring; `None` when the refunded
    product cannot be identified (its rate would be a guess)."""
    if not lineas:
        return None
    total_venta = sum((linea.bruto for linea in lineas), Decimal("0"))

    if reembolsado >= total_venta:
        return LecturaDevolucion(
            ventas=[(linea.bruto, linea.alicuota) for linea in lineas],
            envio=max(Decimal("0"), min(reembolsado - total_venta, envio_del_pago)),
            unidades={linea.key: linea.quantity for linea in lineas},
        )

    lecturas = [
        (linea, n)
        for linea in lineas
        if linea.precio_unitario > 0
        for n in range(1, linea.quantity + 1)
        if Decimal("0") <= reembolsado - linea.precio_unitario * n <= envio_del_pago
    ]
    distintas = {(linea.alicuota, linea.precio_unitario * n) for linea, n in lecturas}
    if len(distintas) == 1:
        ((alicuota, bienes),) = distintas
        lineas_que_explican = {linea.key for linea, _n in lecturas}
        unidades = None
        if len(lineas_que_explican) == 1:
            ((linea, n),) = lecturas
            unidades = {linea.key: n}
        return LecturaDevolucion(ventas=[(bienes, alicuota)], envio=reembolsado - bienes, unidades=unidades)

    alicuotas = {linea.alicuota for linea in lineas}
    if len(alicuotas) == 1:
        return LecturaDevolucion(ventas=[(reembolsado, next(iter(alicuotas)))], envio=Decimal("0"), unidades={})
    return None


def _reembolsado_entero(payment: MlPaymentOps) -> bool:
    return (
        payment.transaction_amount is not None
        and payment.transaction_amount_refunded is not None
        and Decimal(str(payment.transaction_amount_refunded)) >= Decimal(str(payment.transaction_amount)) > 0
    )


def pagos_con_devolucion(payments: Sequence[MlPaymentOps], lineas_venta: Sequence[LineaVenta]) -> List[MlPaymentOps]:
    """The payments whose refund is a refund of the SALE. A payment refunded
    in full is dropped when the remaining payments alone (each net of its own
    refund) already pay every goods line: the buyer paid again, nothing came
    back. When they do not cover the lines, the full refund stays a refund."""
    enteros = [p for p in payments if _reembolsado_entero(p)]
    if not enteros or not lineas_venta:
        return list(payments)
    vigentes = [p for p in payments if not _reembolsado_entero(p)]
    cubierto = sum(
        (Decimal(str(p.transaction_amount or 0)) - Decimal(str(p.transaction_amount_refunded or 0)) for p in vigentes),
        Decimal("0"),
    )
    if cubierto >= sum((linea.bruto for linea in lineas_venta), Decimal("0")):
        return vigentes
    return list(payments)


def unidades_devueltas_by_order(db: Session, order_ids: Sequence[int]) -> Dict[int, Optional[Dict[LineKey, int]]]:
    """Units that came back per line, per order, from the SAME reading
    `descomponer_neto` makes. `{}` for an order without a refund (or a
    money-only one); `None` when the refund cannot be pinned to units (the
    product, or whose units, is unknown) -- a cost built on it is unknown.
    Three bulk queries, whatever the number of orders."""
    order_ids = list(order_ids)
    result: Dict[int, Optional[Dict[LineKey, int]]] = {order_id: {} for order_id in order_ids}
    if not order_ids:
        return result

    pagos: Dict[int, List[MlPaymentOps]] = {}
    envio: Dict[int, Decimal] = {}
    payments, _ = como_quedaron(
        db,
        db.query(MlPaymentOps)
        .filter(MlPaymentOps.order_id.in_(order_ids), MlPaymentOps.status.in_(RELEVANT_PAYMENT_STATUSES))
        .all(),
    )
    for payment in payments:
        pagos.setdefault(payment.order_id, []).append(payment)
        bruto = envio_comprador_de_pago(payment.shipping_amount, payment.payment_id)
        envio[payment.order_id] = envio.get(payment.order_id, Decimal("0")) + (bruto or Decimal("0"))

    con_devolucion = [
        order_id
        for order_id in order_ids
        if any(Decimal(str(p.transaction_amount_refunded or 0)) > 0 for p in pagos.get(order_id, []))
    ]
    if not con_devolucion:
        return result

    quantity_by_key = {
        (it.order_id, it.item_id, it.variation_id): it.quantity
        for it in db.query(MlOrderItemOps).filter(MlOrderItemOps.order_id.in_(con_devolucion))
    }
    lineas: Dict[int, List[LineaVenta]] = {}
    for costo in db.query(MlOrderItemCosto).filter(MlOrderItemCosto.order_id.in_(con_devolucion)):
        quantity = quantity_by_key.get((costo.order_id, costo.item_id, costo.variation_id))
        if quantity is None:
            continue
        lineas.setdefault(costo.order_id, []).append(linea_venta(costo, quantity))

    for order_id in con_devolucion:
        # Same filter as `descomponer_neto`: a superseded payment is no refund.
        reembolsado = sum(
            (
                Decimal(str(p.transaction_amount_refunded or 0))
                for p in pagos_con_devolucion(pagos[order_id], lineas.get(order_id, []))
            ),
            Decimal("0"),
        )
        if reembolsado == 0:
            continue
        lectura = leer_devolucion(reembolsado, lineas.get(order_id, []), envio.get(order_id, Decimal("0")))
        result[order_id] = None if lectura is None else lectura.unidades
    return result


def linea_venta(costo: MlOrderItemCosto, quantity: int) -> LineaVenta:
    """The goods line as the IVA split builds it: the FROZEN unit price times
    the live quantity, rounded to the cent."""
    precio = Decimal(costo.precio_unitario)
    return LineaVenta(
        key=(costo.item_id, costo.variation_id),
        precio_unitario=precio,
        quantity=quantity,
        alicuota=Decimal(costo.iva_pct),
        bruto=(precio * quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    )


def unidades_conservadas(quantity: int, devueltas: Dict[LineKey, int], key: LineKey) -> int:
    """Units the customer kept on one line (never below zero)."""
    return max(0, quantity - devueltas.get(key, 0))
