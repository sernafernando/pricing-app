"""IVA decomposition of a sale's `neto` (ml-ventas-modo-logistico, PR4,
design D8-D12).

`neto` is NOT redefined here -- it stays exactly whatever
`compute_neto_by_order_ids` / `compute_breakdown` already compute
(design D9, pinned by `TestTheTwoPathsToTheNetAgree`). This module produces
a DECOMPOSITION: every component of that net enters at its own IVA-free
value, never a single division of the whole net by one rate.

## Why `neto / 1.21` is wrong

The net mixes items taxed at different rates (measured: 2.368 products at
10,5% vs 1.948 at 21%) with ML's own charges, always taxed at 21%. Per the
verified identity (#1952) `net_received_amount == paid_amount -
sum(seller charges)`, its parts are individually known:

    neto         = venta_bruta - comisiones_brutas - retenciones
    neto_sin_iva = venta_neta  - comisiones_netas  - retenciones

Each component contributes a SIGNED `bruto` to `neto`: positive for a sale
item (it adds to what the seller invoiced), negative for a fee/freight/
withholding (it was already subtracted by ML before handing over the net).
`base`/`iva` are the EXACT split of that same signed amount, so
`base + iva == bruto` always holds and nothing needs a second, independent
rounding.

## The fee enters the chain at its NET value (D10)

A $1.000 fee deducts $1.000 from `neto` and $826,45 from `neto_sin_iva` --
NOT $1.000. Because the deduction SHRINKS, `neto_sin_iva` sits HIGHER than
naively stripping the whole net at a uniform rate would put it. This is
counter-intuitive and is pinned by a test on purpose so nobody "fixes" it
back into the wrong shape.

## Withholdings and residual charges pass through unstripped (D8/D11)

A `type == 'tax'` charge (a withholding) carries no IVA to strip: it enters
BOTH nets identically. `is_seller_charge` and the `charge.type == 'tax'`
branch are REUSED from `breakdown_service` -- see that module's own
docstring: "the ONE place this exclusion is applied... must never be
duplicated". A seller charge that is neither a known fee/freight nor a
`type == 'tax'` withholding is NEVER silently dropped (task 4.12): it is
reported as `CONCEPTO_IVA_NO_DETERMINADO`, passed through exactly like a
withholding, because we do not know its rate and must not invent one.

## Reconciliation is EXACT (D12)

    sum(componente.bruto for componente in componentes) == neto

No tolerance is allowed: a tolerance would launder a real inconsistency
into rounding noise. When it fails, `reconcilia=False`, `diferencia` is
populated, and `neto_sin_iva` is `None` -- the same all-or-nothing
discipline an unknown cost gets (D7): if the net's composition cannot be
accounted for exactly, it cannot be honestly de-IVA'd either. This DOES
fire in production: order 2000018322969636 is the known 1-of-488 mismatch.

## The Flex bonificación is part of the neto, outside the payment

ML pays the Flex "Bonificación por envío" for the operation, but not through
the payment: it is in none of `net_received_amount`'s inputs
(ventas-ml-bonificacion-en-neto). `neto` (everywhere) is therefore

    neto = payment part (net_received_amount, refunds, SIRTAC add-back)
         + bonificación (gross)

and the decomposition keeps the two sides explicit instead of loosening the
equality: the PAYMENT components (`fuera_del_pago=False`) still reconcile to
the cent against the payment part alone (`diferencia`, `reconcilia`), and the
bonificación is its own component (`fuera_del_pago=True`) that adds its gross
to `neto` and its base to `neto_sin_iva`. A gap in the payment can never be
absorbed by the bonificación, and no tolerance is introduced.

The Flex shipping the buyer paid when NO payment of the shipment carries it
(flex-envio-comprador, `envio_comprador.py`) follows the same rule: a
`fuera_del_pago` "Envío cobrado al comprador" component, gross in `neto`,
base in `neto_sin_iva` and in the "% de varios" base.

## The seller-funded coupon is a charge without IVA

`coupon_fee` (`type == 'coupon'`) is the part of a buyer's coupon the seller
funds; ML deducts it from `net_received_amount`. The sale is still invoiced at
the full price, so the goods line does not shrink: the fee is one more
payment-side deduction, at 0% because ML does not invoice it (no IVA credit).
The buyer-side `coupon_code` and ML's `coupon_rebate` stay out -- the
full-price goods line already carries them.

## A refund is a negative sale at the refunded product's rate

ML never lowers an item's `quantity` when part of a sale is refunded, while
`payment_effective_net` already took the refund off `neto`. The refund enters
as a "Devolución" component at the refunded product's own rate, so a partial
refund reconciles to the cent. A multi-rate order needs the product to be
identified (see `_componentes_devolucion`); when it cannot be, the split stays
unresolved under `RAZON_DEVOLUCION_SIN_PRODUCTO` instead of guessing a rate.

Nothing here performs fiscal crediting or builds a libro IVA (D13) -- the
per-component, per-rate figures are a free byproduct of the decomposition,
not a feature built for a consumer that does not exist yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.models.ml_order_item_costo import MlOrderItemCosto
from app.models.ml_orders_ops import MlOrderItemOps
from app.models.ml_payments import MlPaymentCharge, MlPaymentOps
from app.services.ml_ventas_desglose.bonificacion_flex import resolve_bonificacion_flex_by_order_ids
from app.services.ml_ventas_desglose.breakdown_service import (
    CHARGE_LABELS,
    CONCEPTO_BONIFICACION_ENVIO,
    CONCEPTO_CUPON_VENDEDOR,
    CONCEPTO_ENVIO_COMPRADOR,
    RELEVANT_PAYMENT_STATUSES,
    debitos_creditos_total,
    informational_rule,
    is_seller_charge,
    is_seller_coupon_fee,
    net_amount,
    payment_effective_net,
    shipping_label,
    tax_label,
)
from app.services.ml_ventas_desglose.tax_treatment import TaxTreatment
from app.services.ml_ventas_desglose.envio_comprador import (
    EnvioCompradorOrden,
    envio_comprador_de_pago,
    resolve_envio_comprador_flex_by_order_ids,
)

# ML's own IVA rate on its fees and freight -- authoritative per the
# maintainer, not a measurement. One edit here if it ever moves.
IVA_ML_PCT = Decimal("21")
IVA_ML_DIVISOR = Decimal("1") + IVA_ML_PCT / Decimal("100")

CONCEPTO_VENTA_ITEM = "Venta"

# gauss-devoluciones: ML never lowers an item's `quantity` on a refund, but the
# payment's net already lost the refunded amount. The refund therefore enters as
# a NEGATIVE sale at the refunded product's own rate (owner, 2026-12-21), and the
# part of a refund above the goods is the buyer's shipping given back, at ML's
# 21% like the shipping itself. Neither touches the "% de varios" base, which
# reads `CONCEPTO_VENTA_ITEM` only.
CONCEPTO_DEVOLUCION_VENTA = "Devolución"
CONCEPTO_DEVOLUCION_ENVIO = "Devolución de envío"

# The seller-funded coupon carries no IVA credit: ML does not invoice it
# (owner's accounting decision, 2026-10-14). Zero, not `None`: the rate IS
# known, it is simply nil -- `None` means "no rate applies / unknown".
IVA_CUPON_VENDEDOR_PCT = Decimal("0")

# A seller charge that is neither a known fee/freight nor a `type='tax'`
# withholding. Reported, never dropped (task 4.12) -- mirrors `tax_label`'s
# discipline of never discarding an unrecognised name.
CONCEPTO_IVA_NO_DETERMINADO = "IVA no determinado"

# `CONCEPTO_ENVIO_COMPRADOR` (the buyer's shipping component) lives in `breakdown_service`, re-exported here.

# The débitos/créditos tax paid a SECOND time on withdrawal from Mercado
# Pago (ml-ventas-neto-iibb-varios R2). Carries no IVA (it is a tax, not a
# rate applied to goods); it lowers `neto_sin_iva` but never `neto` itself
# -- see the module docstring's reconciliation invariant.
CONCEPTO_DEBITOS_CREDITOS_RETIRO = "Impuesto a los débitos y créditos (retiro)"

# Facts that make a per-rate decomposition IMPOSSIBLE, as opposed to merely
# unbalanced. Reported by name for the same reason `breakdown_service` names
# its own incomplete reasons: "it does not reconcile" sends the reader
# hunting for an arithmetic bug that is not there.
# A refund whose product cannot be identified (several lines at different
# rates and an amount no single line explains): the refund's rate is unknown,
# so the split stays unresolved and says why.
RAZON_DEVOLUCION_SIN_PRODUCTO = "devolucion_producto_no_identificado"
# Not a razón any more (an identified refund no longer blocks the split): the
# stored Total Gauss reason (`compute.py`) for a refunded sale that still does
# not reconcile, so it never reads "IVA no concilia".
RAZON_VENTA_CON_DEVOLUCION = "venta_con_devolucion"
RAZON_ITEM_SIN_CANTIDAD = "item_sin_cantidad"
RAZON_ITEM_SIN_COSTO_CONGELADO = "item_sin_costo_congelado"
RAZON_SIN_PAGOS_SINCRONIZADOS = "sin_pagos_sincronizados"
# A frozen cost whose item row is gone -- the MIRROR of
# `item_sin_costo_congelado`, and it needs its own name: calling this one
# "item without frozen cost" says the opposite of what happened.
RAZON_COSTO_SIN_ITEM = "costo_sin_item"

_CENT = Decimal("0.01")


@dataclass(frozen=True)
class ComponenteIVA:
    concepto: str
    alicuota: Optional[Decimal]  # None = carries no IVA (withholding / residual)
    bruto: Decimal
    base: Decimal
    iva: Decimal  # base + iva == bruto, EXACTLY
    # ml-ventas-neto-iibb-varios R1: a SIRTAC withholding is displayed
    # (bruto/base/iva keep their passthrough value) but contributes ZERO to
    # `suma_bruto` / `neto_sin_iva` -- it was already added back into
    # `neto` by `payment_effective_net`, so counting it here too would
    # double it. Every other component stays `informativo=False`.
    informativo: bool = False
    # ventas-ml-bonificacion-en-neto: the component is part of the neto and of
    # `neto_sin_iva`, but it is NOT inside the payment's `net_received_amount`
    # (the Flex bonificación, and the Flex buyer-paid shipping no payment
    # carries -- flex-envio-comprador: ML pays both for the operation, outside
    # the payment). The payment-side reconciliation leaves it out and checks it
    # on its own, so it can never absorb a gap in the payment.
    fuera_del_pago: bool = False


@dataclass(frozen=True)
class DescomposicionNeto:
    """The net, split per IVA rate.

    `neto_sin_iva` is `None` whenever the split cannot be trusted -- either
    the components do not add up to `neto` exactly, or `razones` names
    something that makes a per-rate split undeterminable from what we
    store. A number here is always one that reconciles to the cent.
    """

    componentes: List[ComponenteIVA]
    neto_sin_iva: Optional[Decimal]
    reconcilia: bool
    # `None` when there is nothing to reconcile at all (no synced payments).
    # Zero would read as a perfect balance.
    diferencia: Optional[Decimal]
    razones: List[str] = field(default_factory=list)
    # ml-ventas-neto-iibb-varios R2: the non-refunded débitos/créditos
    # charge amount, doubled as an extra IVA-free component. 0 (never
    # None) when the order carries no such charge -- it is a known
    # absence, not an unresolved one. The reconciliation target becomes
    # `neto - debitos_creditos_retiro`.
    debitos_creditos_retiro: Decimal = Decimal("0")
    # ml-ventas-neto-iibb-varios R3 (PR2): Σ base of the `CONCEPTO_VENTA_ITEM`
    # components -- the goods, without IVA, at each item's own rate. `None`
    # whenever the goods side itself cannot be trusted: no relevant
    # payments, no items at all, or any of `RAZON_ITEM_SIN_COSTO_CONGELADO`,
    # `RAZON_ITEM_SIN_CANTIDAD`, `RAZON_COSTO_SIN_ITEM` fired. Independent
    # of `reconcilia` (design D4): the goods split does not depend on ML's
    # charges matching the net -- `RAZON_DEVOLUCION_SIN_PRODUCTO` withholds
    # `neto_sin_iva` but does NOT, by itself, withhold this base, since the
    # per-item goods split remains exactly known regardless of what the
    # charges side did. A refund (`CONCEPTO_DEVOLUCION_*`) never moves it.
    base_venta_sin_iva: Optional[Decimal] = None
    # ventas-ml-varios-base-envio: the base of the "% de varios" = the goods
    # without IVA (`base_venta_sin_iva`) + the shipping the buyer paid + the
    # Flex bonificación, each WITHOUT IVA. `None` exactly when
    # `base_venta_sin_iva` is: the shipping can only add to a goods side we
    # trust, it never makes an unresolved base look resolved. Built from the
    # SAME resolvers that feed the components below, never re-derived from
    # `componentes` -- and NEVER from `neto_sin_iva`, which carries the
    # bonificación too (ventas-ml-bonificacion-en-neto): that would count it
    # twice.
    base_varios: Optional[Decimal] = None
    # The shipping the buyer paid, gross / net, for the API's gross-net-IVA
    # breakdown (IVA books): the payments' `shipping_amount`, or the Flex
    # fallback when no payment carries it. `None` = the buyer paid none (or it
    # is unreadable).
    envio_comprador: Optional[EnvioCompradorOrden] = None
    # gauss-devoluciones: some relevant payment carries a refund.
    con_devolucion: bool = False
    # Every relevant payment refunded in full (`transaction_amount_refunded >=
    # transaction_amount`). With a cancelled order this is "not a sale"
    # (`compute.py`, fix b).
    reembolso_total: bool = False


@dataclass(frozen=True)
class _LineaVenta:
    precio_unitario: Decimal
    quantity: int
    alicuota: Decimal
    bruto: Decimal


def _componentes_devolucion(
    reembolsado: Decimal, lineas: Sequence[_LineaVenta], envio_del_pago: Decimal
) -> Optional[List[ComponenteIVA]]:
    """The refund as negative components, or `None` when the refunded product
    cannot be identified (its rate would be a guess).

    - Refund >= every line: everything came back, each line at its own rate;
      the excess is the buyer's shipping given back (capped at what the
      payments carried; anything beyond stays as `diferencia`).
    - Partial refund: the amount is read as `n` units of one line, plus (when
      the payments carried buyer shipping) up to that shipping. When every
      such reading agrees on ONE rate and ONE goods amount, the goods go at
      that rate and the rest is shipping at ML's 21% -- several candidate
      lines at the same rate still identify it (the rate is what matters).
    - No single reading: with one rate across the lines, the whole refund
      goes at that rate; with several rates, `None`.
    """
    if not lineas:
        return None
    total_venta = sum((linea.bruto for linea in lineas), Decimal("0"))
    componentes: List[ComponenteIVA] = []

    def _venta(bruto: Decimal, alicuota: Decimal) -> ComponenteIVA:
        base, iva = _split(bruto, Decimal("1") + alicuota / Decimal("100"))
        return ComponenteIVA(concepto=CONCEPTO_DEVOLUCION_VENTA, alicuota=alicuota, bruto=bruto, base=base, iva=iva)

    def _envio(monto: Decimal) -> ComponenteIVA:
        base, iva = _split(-monto, IVA_ML_DIVISOR)
        return ComponenteIVA(concepto=CONCEPTO_DEVOLUCION_ENVIO, alicuota=IVA_ML_PCT, bruto=-monto, base=base, iva=iva)

    if reembolsado >= total_venta:
        componentes.extend(_venta(-linea.bruto, linea.alicuota) for linea in lineas)
        envio = min(reembolsado - total_venta, envio_del_pago)
        if envio > 0:
            componentes.append(_envio(envio))
        return componentes

    lecturas = {
        (linea.alicuota, linea.precio_unitario * n)
        for linea in lineas
        if linea.precio_unitario > 0
        for n in range(1, linea.quantity + 1)
        if Decimal("0") <= reembolsado - linea.precio_unitario * n <= envio_del_pago
    }
    if len(lecturas) == 1:
        ((alicuota, bienes),) = lecturas
        componentes.append(_venta(-bienes, alicuota))
        if reembolsado > bienes:
            componentes.append(_envio(reembolsado - bienes))
        return componentes

    alicuotas = {linea.alicuota for linea in lineas}
    if len(alicuotas) == 1:
        return [_venta(-reembolsado, next(iter(alicuotas)))]
    return None


def _split(bruto: Decimal, divisor: Decimal) -> Tuple[Decimal, Decimal]:
    """Splits a SIGNED gross amount into `(base, iva)` at `divisor`.

    `iva` is the exact remainder of `bruto - base`, never computed
    independently -- so `base + iva == bruto` holds by construction, with
    no orphan cent, regardless of `bruto`'s sign."""
    sign = Decimal("1") if bruto >= 0 else Decimal("-1")
    base_magnitude = (abs(bruto) / divisor).quantize(_CENT, rounding=ROUND_HALF_UP)
    base = sign * base_magnitude
    iva = bruto - base
    return base, iva


def _passthrough(bruto: Decimal) -> Tuple[Decimal, Decimal]:
    """A withholding or a residual, unrecognised seller charge: no rate is
    known (or none applies), so it enters both nets identically (D8/D11)."""
    return bruto, Decimal("0")


def descomponer_neto(db: Session, order_ids: Sequence[int]) -> Dict[int, DescomposicionNeto]:
    """One `DescomposicionNeto` per `order_id`, each resolved
    INDEPENDENTLY -- mirrors `compute_neto_by_order_ids`'s bulk-by-order_ids
    shape (D1), never one query per order regardless of how many are
    requested together."""
    order_ids = list(order_ids)
    result: Dict[int, DescomposicionNeto] = {}
    if not order_ids:
        return result

    payments = db.query(MlPaymentOps).filter(MlPaymentOps.order_id.in_(order_ids)).all()
    payments_by_order: Dict[int, List[MlPaymentOps]] = {}
    for payment in payments:
        payments_by_order.setdefault(payment.order_id, []).append(payment)

    relevant_payments = [p for p in payments if p.status in RELEVANT_PAYMENT_STATUSES]
    payment_ids = [p.payment_id for p in relevant_payments]

    charges: List[MlPaymentCharge] = []
    if payment_ids:
        charges = db.query(MlPaymentCharge).filter(MlPaymentCharge.payment_id.in_(payment_ids)).all()
    charges_by_payment: Dict[int, List[MlPaymentCharge]] = {}
    for charge in charges:
        charges_by_payment.setdefault(charge.payment_id, []).append(charge)

    costos = db.query(MlOrderItemCosto).filter(MlOrderItemCosto.order_id.in_(order_ids)).all()
    costos_by_order: Dict[int, List[MlOrderItemCosto]] = {}
    for costo in costos:
        costos_by_order.setdefault(costo.order_id, []).append(costo)

    items = db.query(MlOrderItemOps).filter(MlOrderItemOps.order_id.in_(order_ids)).all()
    # Assigning, not summing: `uq_ml_order_item_ops_order_item_variation`
    # makes this triple unique (with `postgresql_nulls_not_distinct`), so a
    # later row cannot silently replace an earlier one. Summing would not be
    # the safer choice, it would be the wrong one -- it would double a
    # quantity the constraint forbids from existing twice.
    quantity_by_key: Dict[Tuple[int, str, Optional[int]], Optional[int]] = {
        (it.order_id, it.item_id, it.variation_id): it.quantity for it in items
    }
    items_by_order: Dict[int, int] = {}
    for it in items:
        items_by_order[it.order_id] = items_by_order.get(it.order_id, 0) + 1

    bonificacion_by_order = resolve_bonificacion_flex_by_order_ids(db, order_ids, IVA_ML_DIVISOR)
    envio_flex_by_order = resolve_envio_comprador_flex_by_order_ids(db, order_ids, IVA_ML_DIVISOR)
    treatment = TaxTreatment.load(db, order_ids)

    for order_id in order_ids:
        order_relevant = [p for p in payments_by_order.get(order_id, []) if p.status in RELEVANT_PAYMENT_STATUSES]
        if not order_relevant:
            # NAMED, and `diferencia=None` rather than zero. Without the
            # reason, "payments have not synced yet" and "the components do
            # not add up" look identical from outside -- both empty
            # `neto_sin_iva`, both `reconcilia=False` -- which is the badge
            # that lies `breakdown_service` keeps two distinct reasons to
            # avoid. And a zero difference would claim a perfect balance in
            # the one case where there is nothing to balance at all.
            result[order_id] = DescomposicionNeto(
                componentes=[],
                neto_sin_iva=None,
                reconcilia=False,
                diferencia=None,
                razones=[RAZON_SIN_PAGOS_SINCRONIZADOS],
            )
            continue

        neto = Decimal("0")
        is_informational = informational_rule(treatment, order_id)
        seller_charges: List[MlPaymentCharge] = []
        coupon_fees: List[MlPaymentCharge] = []
        for payment in order_relevant:
            payment_charges = charges_by_payment.get(payment.payment_id, [])
            order_seller_charges = [c for c in payment_charges if is_seller_charge(c.type, c.name)]
            order_coupon_fees = [c for c in payment_charges if is_seller_coupon_fee(c.type, c.name)]
            neto += payment_effective_net(
                payment, order_seller_charges, coupon_fees=order_coupon_fees, is_informational=is_informational
            )
            seller_charges.extend(order_seller_charges)
            coupon_fees.extend(order_coupon_fees)

        componentes: List[ComponenteIVA] = []
        razones: List[str] = []

        # Sale, PER ITEM -- its OWN frozen alicuota, never a single 21
        # applied to the whole order (D8, task 4.8). Uses the FROZEN
        # `precio_unitario`/`iva_pct` (design D4/D6); quantity is read live
        # from `MlOrderItemOps` -- it is not a fiscal fact that gets frozen.
        # COUNTS, not all-or-nothing. PR3 freezes only on new ingestions,
        # so an order can easily carry three items with two frozen rows --
        # the goods side is then short by one item, the sum stops closing,
        # and the first version of this check stayed silent because it
        # demanded ZERO frozen rows. A partial snapshot is exactly as
        # unaccountable as no snapshot, and silence here reads as an
        # arithmetic bug in this module rather than as the missing rows it
        # actually is.
        #
        # `<` is enough, and deliberately so. MORE frozen rows than items
        # means at least one of them has no item row -- the keys are
        # unique -- and the per-item loop below already names that as
        # `costo_sin_item`. A `!=` here would add a branch no test can
        # reach, which is a worse kind of dead code than none: it looks
        # like a guarded case.
        #
        # An order with NO items at all needs no reason: its whole net is
        # unaccounted, `diferencia` equals `neto`, and that says it plainly.
        items_esperados = items_by_order.get(order_id, 0)
        if items_esperados and len(costos_by_order.get(order_id, [])) < items_esperados:
            razones.append(RAZON_ITEM_SIN_COSTO_CONGELADO)

        lineas_venta: List[_LineaVenta] = []
        for costo in costos_by_order.get(order_id, []):
            key = (costo.order_id, costo.item_id, costo.variation_id)
            # `key in` FIRST: `.get()` returns None both when the item row
            # is missing entirely (an orphan frozen cost) and when the row
            # exists with a NULL quantity. Reporting the first as
            # "item without quantity" names the wrong thing, which is the
            # lying-badge failure this module keeps insisting on avoiding.
            if key not in quantity_by_key:
                if RAZON_COSTO_SIN_ITEM not in razones:
                    razones.append(RAZON_COSTO_SIN_ITEM)
                continue
            quantity = quantity_by_key[key]
            if quantity is None:
                # NAMED, never a bare `continue`: without the quantity this
                # item contributes nothing and the order stops reconciling,
                # which reads exactly like an arithmetic bug elsewhere.
                if RAZON_ITEM_SIN_CANTIDAD not in razones:
                    razones.append(RAZON_ITEM_SIN_CANTIDAD)
                continue
            bruto = (costo.precio_unitario * quantity).quantize(_CENT, rounding=ROUND_HALF_UP)
            divisor = Decimal("1") + Decimal(costo.iva_pct) / Decimal("100")
            base, iva = _split(bruto, divisor)
            componentes.append(
                ComponenteIVA(
                    concepto=CONCEPTO_VENTA_ITEM,
                    alicuota=Decimal(costo.iva_pct),
                    bruto=bruto,
                    base=base,
                    iva=iva,
                )
            )
            lineas_venta.append(
                _LineaVenta(
                    precio_unitario=Decimal(costo.precio_unitario),
                    quantity=quantity,
                    alicuota=Decimal(costo.iva_pct),
                    bruto=bruto,
                )
            )

        # Shipping the BUYER paid is inside `net_received_amount`, so it has
        # to appear on the positive side too or the sum can never reach it.
        # The ML-funded coupon does not: it is already inside the item price
        # (see `CONCEPTO_ENVIO_COMPRADOR`).
        # `order_relevant`, NOT every payment: `neto` was built from the
        # relevant ones only, so adding a rejected payment's shipping here
        # would inflate the positive side against a net that never saw it.
        #
        # ventas-ml-varios-base-envio: the "% de varios" base reads these SAME
        # components (one per payment, through `envio_comprador_de_pago`), so
        # the line and the base cannot disagree.
        envio_bruto = Decimal("0")
        envio_neto = Decimal("0")
        for payment in order_relevant:
            bruto = envio_comprador_de_pago(payment.shipping_amount, payment.payment_id)
            if bruto is not None:
                base, iva = _split(bruto, IVA_ML_DIVISOR)
                componentes.append(
                    ComponenteIVA(
                        concepto=CONCEPTO_ENVIO_COMPRADOR, alicuota=IVA_ML_PCT, bruto=bruto, base=base, iva=iva
                    )
                )
                envio_bruto += bruto
                envio_neto += base

        # gauss-devoluciones (fix a): the refund `payment_effective_net`
        # already took off `neto`, as a negative sale at the refunded
        # product's rate. `order_relevant` only, like `neto` itself.
        reembolsado = sum(
            (Decimal(str(p.transaction_amount_refunded or 0)) for p in order_relevant),
            Decimal("0"),
        )
        con_devolucion = reembolsado > 0
        reembolso_total = con_devolucion and all(
            p.transaction_amount is not None
            and p.transaction_amount_refunded is not None
            and Decimal(str(p.transaction_amount_refunded)) >= Decimal(str(p.transaction_amount))
            for p in order_relevant
        )
        if con_devolucion:
            devolucion = _componentes_devolucion(reembolsado, lineas_venta, envio_bruto)
            if devolucion is None:
                razones.append(RAZON_DEVOLUCION_SIN_PRODUCTO)
            else:
                componentes.extend(devolucion)

        for charge in seller_charges:
            name = charge.name or ""
            # ORDER MATTERS, and it matches `compute_breakdown`'s exactly:
            # the NAME is consulted first, `type == "tax"` second. The two
            # modules must classify one charge the same way -- a charge
            # typed `tax` whose name is a known fee would otherwise pass
            # without IVA here and be labelled a commission there, which is
            # the very divergence `TestTheTwoPathsToTheNetAgree` exists to
            # catch. If this order ever changes, change it in BOTH.
            if name in CHARGE_LABELS or name.startswith("shp_"):
                # ML fee or freight -- ALWAYS 21% (D8/D10), always at its
                # NET value: this IS the deduction, not a gross line
                # reported alongside one.
                bruto = -net_amount(charge)
                base, iva = _split(bruto, IVA_ML_DIVISOR)
                concepto = CHARGE_LABELS.get(name) or shipping_label(name)
                componentes.append(
                    ComponenteIVA(concepto=concepto, alicuota=IVA_ML_PCT, bruto=bruto, base=base, iva=iva)
                )
            elif charge.type == "tax":
                # Withholding -- reused branch, see module docstring; never
                # a parallel name list (D11, task 4.7).
                bruto = -net_amount(charge)
                base, iva = _passthrough(bruto)
                componentes.append(
                    ComponenteIVA(
                        # Through `tax_label`, like every other line: the raw
                        # slug would show the operator
                        # `tax_withholding_sirtac-buenos_aires` next to
                        # "Cargo por vender" and "Envíos (Colecta)". That
                        # function already spells all 24 provinces out for
                        # exactly this reason.
                        # `tax_label` unguarded, exactly like
                        # `compute_breakdown`: it already answers
                        # "Impuestos" for a nameless charge. The inline
                        # guard that used to sit here invented a THIRD
                        # answer for that case, so one charge read
                        # "IVA no determinado" on this surface and
                        # "Impuestos" on the other.
                        concepto=tax_label(name),
                        alicuota=None,
                        bruto=bruto,
                        base=base,
                        iva=iva,
                        # R1: an informational withholding (SIRTAC, or what a
                        # configured period says) is displayed but excluded
                        # from `suma_bruto`/`neto_sin_iva` below -- it was
                        # already added back into `neto` by
                        # `payment_effective_net`.
                        informativo=is_informational(charge),
                    )
                )
            else:
                # Residual seller charge: not a known fee/freight, not a
                # withholding. Reported, never dropped (task 4.12) -- we do
                # not know its rate, so it passes through like a
                # withholding rather than being guessed at 21%.
                bruto = -net_amount(charge)
                base, iva = _passthrough(bruto)
                componentes.append(
                    ComponenteIVA(concepto=CONCEPTO_IVA_NO_DETERMINADO, alicuota=None, bruto=bruto, base=base, iva=iva)
                )

        # The seller-funded coupon (`coupon_fee`): ML deducted it from
        # `net_received_amount`, so the payment side cannot close without it
        # (payment 183096662957 missed by exactly its 2560). The sale is
        # invoiced at the FULL price -- the goods line above stays
        # `unit_price * quantity` -- and this is a seller cost ML does not
        # invoice: no IVA credit, so 0% and all of it is base. Inside the
        # payment sum, never `fuera_del_pago` nor `informativo`.
        for charge in coupon_fees:
            bruto = -net_amount(charge)
            if bruto != 0:
                componentes.append(
                    ComponenteIVA(
                        concepto=CONCEPTO_CUPON_VENDEDOR,
                        alicuota=IVA_CUPON_VENDEDOR_PCT,
                        bruto=bruto,
                        base=bruto,
                        iva=Decimal("0"),
                    )
                )

        # R2: the débitos/créditos tax is paid a SECOND time on withdrawal
        # from Mercado Pago -- unconditional on every order carrying a
        # non-refunded `collector-debitos_creditos` charge, independent of
        # whether SIRTAC is present. Computed ONCE, here, the only producer
        # (D3) -- `compute_breakdown` never sees this, so displayed `neto`
        # never moves for it.
        extra_debitos_creditos = debitos_creditos_total(seller_charges, is_informational=is_informational)
        if extra_debitos_creditos != 0:
            bruto = -extra_debitos_creditos
            componentes.append(
                ComponenteIVA(
                    concepto=CONCEPTO_DEBITOS_CREDITOS_RETIRO,
                    alicuota=None,
                    bruto=bruto,
                    base=bruto,
                    iva=Decimal("0"),
                    informativo=False,
                )
            )

        # flex-envio-comprador: the Flex shipping the buyer paid that NO payment
        # of the shipment carries (`envio_comprador.py`). Same 21%, same label
        # as the payment's, but outside `net_received_amount`, so it is
        # `fuera_del_pago` exactly like the bonificación below. Appended before
        # the bonificación, so the component order stays envío, bonificación. The resolver
        # never yields it when a payment carries the shipping, so the two
        # sources can never both count.
        envio_flex = envio_flex_by_order.get(order_id)
        if envio_flex is not None:
            componentes.append(
                ComponenteIVA(
                    concepto=CONCEPTO_ENVIO_COMPRADOR,
                    alicuota=IVA_ML_PCT,
                    bruto=envio_flex.bruto,
                    base=envio_flex.neto,
                    iva=envio_flex.bruto - envio_flex.neto,
                    fuera_del_pago=True,
                )
            )
            envio_bruto += envio_flex.bruto
            envio_neto += envio_flex.neto

        envio_comprador = EnvioCompradorOrden(bruto=envio_bruto, neto=envio_neto) if envio_bruto > 0 else None

        # ventas-ml-bonificacion-en-neto: what ML pays the seller for the Flex
        # shipping it delivers is part of the operation's neto. At ML's 21%
        # like every ML-side figure (`IVA_ML_PCT`) -- the maintainer's own rule,
        # 8990 -> 7429,75. It is a REAL component (it adds to `neto_sin_iva`
        # and its IVA is a real part of the split), but it is NOT inside
        # `net_received_amount`: `fuera_del_pago` keeps it out of the payment
        # reconciliation below, which is therefore as exact as before.
        # Per-order SHARE of the shipment's amount (see `bonificacion_flex`),
        # so a pack's components add up to ONE bonificación.
        bonificacion = bonificacion_by_order.get(order_id)
        if bonificacion is not None:
            componentes.append(
                ComponenteIVA(
                    concepto=CONCEPTO_BONIFICACION_ENVIO,
                    alicuota=IVA_ML_PCT,
                    bruto=bonificacion.bruto,
                    base=bonificacion.neto,
                    iva=bonificacion.bruto - bonificacion.neto,
                    fuera_del_pago=True,
                )
            )

        # Non-informational components only: the SIRTAC line is displayed
        # but excluded (R1), so it can never move this sum. The extra
        # débitos/créditos component IS included, which is exactly why the
        # reconciliation target below subtracts it from `neto` too.
        no_informativos = [c for c in componentes if not c.informativo]
        # The PAYMENT side reconciles against `net_received_amount` alone
        # (`neto` here is built from the payments only); the bonificación is
        # accounted for separately and explicitly, never folded into this
        # equality. No tolerance anywhere (D12).
        del_pago = [c for c in no_informativos if not c.fuera_del_pago]
        suma_bruto = sum((c.bruto for c in del_pago), Decimal("0"))
        objetivo = neto - extra_debitos_creditos
        diferencia = objetivo - suma_bruto
        reconcilia = diferencia == Decimal("0")

        # Both gates, not just the arithmetic one: a decomposition can add
        # up and still be untrustworthy (a refund whose items we cannot
        # identify), and one that does not add up is never trustworthy.
        confiable = reconcilia and not razones
        neto_sin_iva = sum((c.base for c in no_informativos), Decimal("0")) if confiable else None

        # ml-ventas-neto-iibb-varios R3 (PR2, design D4): the "% de varios"
        # base -- Σ base of the goods components ONLY, at each item's own
        # frozen rate. Independent of `reconcilia`/`confiable` above (those
        # gate the CHARGES side matching the net; this is the goods side
        # alone). Blocked only by the three item-level razones, which mean
        # the goods themselves are not fully accounted for -- never by
        # `RAZON_DEVOLUCION_SIN_PRODUCTO` alone.
        item_razones_bloqueantes = {
            RAZON_ITEM_SIN_COSTO_CONGELADO,
            RAZON_ITEM_SIN_CANTIDAD,
            RAZON_COSTO_SIN_ITEM,
        }
        base_venta_sin_iva = (
            sum((c.base for c in componentes if c.concepto == CONCEPTO_VENTA_ITEM), Decimal("0"))
            if items_esperados and not (item_razones_bloqueantes & set(razones))
            else None
        )

        base_varios = (
            base_venta_sin_iva
            + (envio_comprador.neto if envio_comprador is not None else Decimal("0"))
            + (bonificacion.neto if bonificacion is not None else Decimal("0"))
            if base_venta_sin_iva is not None
            else None
        )

        result[order_id] = DescomposicionNeto(
            componentes=componentes,
            neto_sin_iva=neto_sin_iva,
            reconcilia=reconcilia,
            diferencia=diferencia,
            razones=razones,
            debitos_creditos_retiro=extra_debitos_creditos,
            base_venta_sin_iva=base_venta_sin_iva,
            base_varios=base_varios,
            envio_comprador=envio_comprador,
            con_devolucion=con_devolucion,
            reembolso_total=reembolso_total,
        )

    return result
