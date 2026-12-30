"""The single producer of Gauss metrics (design D7). `compute_order_metrics`
WRAPS the existing formula functions -- `compute_neto_by_order_ids`,
`descomponer_neto`, `calcular_total_gauss` -- and returns identical values to
calling those directly. No second formula anywhere.

Pure reads, bulk by `order_ids`, no writes and no commit."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps, MlShipmentOps
from app.services.ml_daily_metrics.sales import frozen_cost_of_item
from app.services.ml_ventas_desglose.breakdown_service import compute_neto_by_order_ids
from app.services.ml_ventas_desglose.deducciones import (
    CostoMercaderiaDeduccion,
    EnvioFlexDeduccion,
    calcular_total_gauss,
)
from app.services.ml_ventas_desglose.devoluciones import unidades_conservadas, unidades_devueltas_by_order
from app.services.ml_ventas_desglose.flex_cancelado import (
    CANCELADA,
    SituacionVenta,
    envios_flex_cancelados,
    situacion_de_venta,
)
from app.services.ml_ventas_desglose.iva import (
    RAZON_DEVOLUCION_SIN_PRODUCTO,
    RAZON_VENTA_CON_DEVOLUCION,
    descomponer_neto,
)
from app.services.ml_ventas_desglose.pagos_cubiertos import pagos_cubiertos_por_orden
from app.services.order_metrics.constants import CURRENT_FORMULA_VERSION
from app.services.order_metrics.types import GaussStatus, OrderMetrics

logger = logging.getLogger(__name__)


# `ml_order_metrics.markup_pct` is NUMERIC(9, 2): anything whose absolute
# value exceeds this cannot be stored, and on Postgres the INSERT would raise
# and abort the caller's whole transaction (the sweep batch, through
# `persistir_total_gauss`).
MARKUP_PCT_MAX = Decimal("9999999.99")

_CENT = Decimal("0.01")


def normalize_markup_pct(
    markup_pct: Optional[Decimal],
    costo_mercaderia: Optional[Decimal],
    gauss_status: GaussStatus,
    *,
    order_id: int,
    field: str = "markup_pct",
) -> Optional[Decimal]:
    """The markup to STORE, or None when it is unknown.

    The producer must never raise on the write path, so every value the
    stored row cannot hold, or that contradicts the order's own state,
    becomes NULL (unknown) with a warning -- never clamped, never
    fabricated:

    - no cost, or a zero cost: division by zero, same rule as
      `deducciones.py` (~562-571);
    - an unresolved order: its Total Gauss is NULL, so no markup can exist;
    - a value beyond `MARKUP_PCT_MAX`: e.g. a 0.01 frozen unit cost on a
      normal-priced order. A markup of millions of percent is a data
      problem in the cost, not a number worth showing.
    """
    if markup_pct is None:
        return None
    reason = None
    if costo_mercaderia is None or costo_mercaderia == 0:
        reason = "cost is missing or zero"
    elif gauss_status == GaussStatus.UNRESOLVED:
        reason = "order is unresolved"
    elif abs(markup_pct) > MARKUP_PCT_MAX:
        reason = "value exceeds the stored column"
    if reason is None:
        return markup_pct
    logger.warning(
        "order_metrics: %s=%s normalized to None for order_id=%s (%s; cost=%s)",
        field,
        markup_pct,
        order_id,
        reason,
        costo_mercaderia,
    )
    return None


def costo_tp_by_order(db: Session, order_ids: Sequence[int]) -> Dict[int, Optional[Decimal]]:
    """The TP-Link cost of goods of each order: `costo_tp_unitario_ars x
    quantity` over every item, each rounded to the cent -- the same sum
    `deducciones.CostoMercaderiaDeduccion` makes of the normal cost. `None`
    (Total TP incomplete) when the order has no items, or ANY item has no
    frozen cost row, no quantity or no TP cost: never a partial sum, never 0,
    never the normal cost.

    Each item reaches its cost row through `frozen_cost_of_item` -- the one
    item-to-cost join (same order, same MLA, same variation, NULL matching
    NULL), the key the normal cost resolves by -- in ONE bulk query."""
    rows = (
        db.query(
            MlOrderItemOps.order_id,
            MlOrderItemOps.item_id,
            MlOrderItemOps.variation_id,
            MlOrderItemOps.quantity,
            MlOrderItemCosto.costo_tp_unitario_ars,
        )
        .outerjoin(MlOrderItemCosto, frozen_cost_of_item())
        .filter(MlOrderItemOps.order_id.in_(order_ids))
        .all()
    )
    # gauss-devoluciones: the units the customer KEPT, like the normal cost.
    devueltas_by_order = unidades_devueltas_by_order(db, order_ids)
    lines: Dict[int, List[Tuple[Optional[Decimal], Optional[int]]]] = {}
    for row in rows:
        devueltas = devueltas_by_order.get(row.order_id) or {}
        qty = (
            unidades_conservadas(row.quantity, devueltas, (row.item_id, row.variation_id))
            if row.quantity is not None
            else None
        )
        lines.setdefault(row.order_id, []).append((row.costo_tp_unitario_ars, qty))
    result: Dict[int, Optional[Decimal]] = {}
    for order_id in order_ids:
        order_lines = lines.get(order_id)
        if (
            devueltas_by_order.get(order_id, {}) is None
            or not order_lines
            or any(cost is None or qty is None for cost, qty in order_lines)
        ):
            result[order_id] = None
            continue
        result[order_id] = sum(
            ((Decimal(cost) * qty).quantize(_CENT, rounding=ROUND_HALF_UP) for cost, qty in order_lines), Decimal("0")
        )
    return result


def tp_figures(
    total_gauss: Optional[Decimal],
    costo_mercaderia: Optional[Decimal],
    costo_tp: Optional[Decimal],
    gauss_status: GaussStatus,
    *,
    order_id: int,
) -> Tuple[Optional[Decimal], Optional[Decimal]]:
    """`(total_tp, markup_tp)`. Total TP swaps the normal cost for the TP cost
    in Total Gauss (envío Flex and varios do not depend on cost): `total_gauss
    + costo_mercaderia - costo_tp`, unknown when any of the three is. The
    markup goes through `normalize_markup_pct`, so a zero TP cost or a value
    the column cannot hold is stored as unknown."""
    if total_gauss is None or costo_mercaderia is None or costo_tp is None:
        return None, None
    total_tp = total_gauss + costo_mercaderia - costo_tp
    markup_tp = None
    if costo_tp != 0:
        markup_tp = (total_tp / costo_tp * Decimal("100")).quantize(_CENT, rounding=ROUND_HALF_UP)
    return total_tp, normalize_markup_pct(markup_tp, costo_tp, gauss_status, order_id=order_id, field="markup_tp")


def compute_order_metrics(db: Session, order_ids: Sequence[int]) -> Dict[int, OrderMetrics]:
    """One `OrderMetrics` per `order_id`, resolved with the SAME formula
    functions `persistir_total_gauss` used to call directly
    (`descomponer_neto`, `calcular_total_gauss`) -- never a second formula.
    The query COUNT is NOT identical to the legacy path: this function
    issues two BULK queries the legacy caller did not need -- one existence
    check against `ml_orders_ops` (the `existing_order_ids` filter above,
    the legacy-tolerance skip this class's own docstring describes) and one
    `compute_neto_by_order_ids` call (this dataclass's own `neto` field,
    which `TotalGaussResultado` never carried). Both are bulk, ONE query
    each for the whole batch -- still O(1) per batch, never one per order,
    the same discipline every formula function here already follows.

    An `order_id` with no `ml_orders_ops` row is silently SKIPPED, never
    raised and never present in the returned dict -- the exact tolerance
    the legacy `persistir_total_gauss` had (it iterated whatever came back,
    never indexed a required key). `ml_order_metrics.order_id` carries a
    hard FK to `ml_orders_ops`, so a metrics row for a nonexistent order
    would abort the flush; skipping it here is the only correct choice, not
    just a compatibility shim."""
    order_ids = list(order_ids)
    result: Dict[int, OrderMetrics] = {}
    if not order_ids:
        return result

    orders_by_id = {
        row.order_id: row
        for row in db.query(
            MlOrdersOps.order_id, MlOrdersOps.status, MlOrdersOps.covered_by_marketplace, MlOrdersOps.shipping_id
        )
        .filter(MlOrdersOps.order_id.in_(order_ids))
        .all()
    }
    existing_order_ids = set(orders_by_id)
    order_ids = [order_id for order_id in order_ids if order_id in existing_order_ids]
    if not order_ids:
        return result

    neto_by_order = compute_neto_by_order_ids(db, order_ids)
    descomposiciones = descomponer_neto(db, order_ids)
    neto_sin_iva_by_order = {oid: desc.neto_sin_iva for oid, desc in descomposiciones.items()}
    base_varios_by_order = {oid: desc.base_varios for oid, desc in descomposiciones.items()}

    resultados = calcular_total_gauss(db, order_ids, neto_sin_iva_by_order, base_varios_by_order=base_varios_by_order)
    costo_tp_by_id = costo_tp_by_order(db, order_ids)
    envios_de_canceladas = {
        orders_by_id[oid].shipping_id
        for oid in order_ids
        if orders_by_id[oid].status == CANCELADA and orders_by_id[oid].shipping_id is not None
    }
    cubiertas = pagos_cubiertos_por_orden(db, [oid for oid in order_ids if orders_by_id[oid].status == CANCELADA])
    flex_cancelados = envios_flex_cancelados(db, envios_de_canceladas)
    estado_de_envio: Dict[int, Optional[str]] = {}
    if envios_de_canceladas:
        estado_de_envio = dict(
            db.query(MlShipmentOps.shipment_id, MlShipmentOps.status)
            .filter(MlShipmentOps.shipment_id.in_(sorted(envios_de_canceladas)))
            .all()
        )

    computed_at = datetime.now(timezone.utc)

    for order_id in order_ids:
        resultado = resultados.get(order_id)
        if resultado is None:
            # Legacy tolerance: `persistir_total_gauss` iterated the result
            # dict and never indexed a required key. An order the chain did
            # not return is skipped, never allowed to abort the batch.
            logger.warning("order_metrics: no chain result for order_id=%s -- skipped", order_id)
            continue
        descomposicion = descomposiciones.get(order_id)

        costo_mercaderia: Optional[Decimal] = next(
            (monto for code, monto, _concepto in resultado.lineas if code == CostoMercaderiaDeduccion.code),
            None,
        )

        if resultado.total_gauss is None:
            gauss_status = GaussStatus.UNRESOLVED
            # First blocking line names the reason -- never a generic
            # "unknown" when the chain itself already knows which link
            # broke (design D2 `unresolved_reason`).
            unresolved_reason: Optional[str] = next(
                (code for code, monto, _concepto in resultado.lineas if monto is None),
                None,
            )
            if descomposicion is not None and RAZON_DEVOLUCION_SIN_PRODUCTO in descomposicion.razones:
                # gauss-devoluciones (fix c): an unidentified refunded product
                # is the ROOT cause -- it also leaves the cost unknown (whose
                # units came back?), so it wins over the chain line it breaks.
                unresolved_reason = RAZON_DEVOLUCION_SIN_PRODUCTO
            if unresolved_reason is None:
                # No chain line is unknown, so the gap is upstream of the
                # chain: the starting value itself. Name it rather than
                # storing a reasonless unresolved row.
                #
                # `sin_pagos` is checked FIRST, not last: `descomponer_neto`
                # and `compute_neto_by_order_ids` share the exact same "no
                # relevant (approved) payment" gate, so whenever there is no
                # relevant payment `descomposicion.reconcilia` is ALSO
                # hard-`False` by construction (`iva.py`'s own early
                # return) -- checking `iva_no_reconcilia` first would win
                # every time and `sin_pagos` could never fire. "No payment
                # to reconcile at all" is the more specific, more useful
                # reason for that shared case; `iva_no_reconcilia` is
                # reserved for a payment that DOES count but whose split
                # still does not add up (a real reconciliation failure).
                if neto_by_order.get(order_id) is None:
                    unresolved_reason = "sin_pagos"
                elif (
                    descomposicion is not None
                    and descomposicion.neto_sin_iva is None
                    and descomposicion.reconcilia is False
                ):
                    unresolved_reason = (
                        RAZON_VENTA_CON_DEVOLUCION if descomposicion.con_devolucion else "iva_no_reconcilia"
                    )
                else:
                    unresolved_reason = "neto_sin_iva_desconocido"
        else:
            gauss_status = GaussStatus.PROVISIONAL if resultado.provisional else GaussStatus.OK
            unresolved_reason = None

        total_gauss = resultado.total_gauss
        lineas = resultado.lineas
        provisional_falta = resultado.provisional_falta
        markup_pct = normalize_markup_pct(resultado.markup, costo_mercaderia, gauss_status, order_id=order_id)
        costo_tp = costo_tp_by_id.get(order_id)
        total_tp, markup_tp = tp_figures(total_gauss, costo_mercaderia, costo_tp, gauss_status, order_id=order_id)

        orden = orders_by_id[order_id]
        situacion = situacion_de_venta(
            estado_orden=orden.status,
            cubierta_por_ml=orden.covered_by_marketplace or order_id in cubiertas,
            reembolsada_entera=descomposicion is not None and descomposicion.reembolso_total,
            estado_envio=estado_de_envio.get(orden.shipping_id),
        )
        if situacion is SituacionVenta.DEVUELTA:
            # Given back through a claim (claims-in-total-gauss): the chain above is its real loss. Nothing was sold,
            # so it has no cost of goods and no markup: it never moves an average.
            costo_mercaderia = None
            markup_pct = None
            markup_tp = None
        elif situacion is SituacionVenta.CANCELADA_SIN_ENTREGAR:
            # gauss-devoluciones (fix b): cancelled before it was delivered, not covered by ML and refunded in full
            # is not a sale -- the same answer the Métricas board gives it (`ml_daily_metrics/sales.py`). Total Gauss
            # 0, never `unresolved`; no cost, markup or deduction lines, so it adds nothing to the sums and nothing
            # to the weighted markup (a cost beside a zero total would drag it down for goods that came back).
            gauss_status = GaussStatus.OK
            unresolved_reason = None
            total_gauss = Decimal("0")
            lineas = []
            provisional_falta = None
            envio_cancelado = flex_cancelados.get(orden.shipping_id)
            if envio_cancelado is not None and envio_cancelado.se_cobra:
                # They went to the buyer's home before the cancellation: our
                # logistics charges it all the same (owner, 2026-12-30). An
                # unknown cost is provisional, as in a live Flex sale.
                lineas = [linea for linea in resultado.lineas if linea[0] == EnvioFlexDeduccion.code]
                costo_envio = next((monto for _code, monto, _concepto in lineas), None)
                if costo_envio is None:
                    gauss_status = GaussStatus.PROVISIONAL
                    provisional_falta = EnvioFlexDeduccion.concepto
                else:
                    total_gauss = -costo_envio
            costo_mercaderia = None
            markup_pct = None
            total_tp, markup_tp = None, None

        result[order_id] = OrderMetrics(
            order_id=order_id,
            neto=neto_by_order.get(order_id),
            neto_sin_iva=descomposicion.neto_sin_iva if descomposicion else None,
            iva_reconcilia=descomposicion.reconcilia if descomposicion else None,
            costo_mercaderia=costo_mercaderia,
            total_gauss=total_gauss,
            markup_pct=markup_pct,
            gauss_status=gauss_status,
            provisional_falta=provisional_falta,
            unresolved_reason=unresolved_reason,
            formula_version=CURRENT_FORMULA_VERSION,
            computed_at=computed_at,
            lineas=lineas,
            costo_tp=costo_tp,
            total_tp=total_tp,
            markup_tp=markup_tp,
            tp_incompleto=costo_tp is None,
            devuelta=situacion is SituacionVenta.DEVUELTA,
        )

    return result
