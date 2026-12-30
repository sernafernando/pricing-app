"""A cancelled sale: what it is, and what counts of a Flex one cancelled before it was delivered.

Owner, 2026-12-30: "yo lo daría todos por cancelada, pero con la posibilidad de ponerle un tilde desde el panel de
envíos que diga fueron hasta la casa del cliente la logística lo cobra igual". So such a sale carries neither ML's
bonus nor the buyer's shipping, and our logistics is paid only when they went to the buyer's home.

`situacion_de_venta` is the ONE place that says what a sale is. Every screen, the stored metrics and whatever comes
later read it; nobody writes the conditions again.

The home visit comes from ML and a person can overrule it (`etiquetas_envio.visita_cobrada`). Whether the parcel came
back to the office (`retornado`) is another matter and is not read here.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import String, cast
from sqlalchemy.orm import Session

from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.ml_payments import MlPaymentOps
from app.services.ml_orders_ingestion.mode_resolution import MODO_SELF_SERVICE
from app.services.ml_ventas_desglose.breakdown_service import RELEVANT_PAYMENT_STATUSES
from app.services.ml_ventas_desglose.pagos_cubiertos import pagos_cubiertos_por_orden

CANCELADA = "cancelled"
ENTREGADO = "delivered"


class SituacionVenta(str, Enum):
    CANCELADA_SIN_ENTREGAR = "cancelada_sin_entregar"
    # Delivered and given back through a claim: ML writes "cancelled" on it too.
    DEVUELTA = "devuelta"
    OTRA = "otra"


def reembolso_entero(payments: Sequence[MlPaymentOps]) -> bool:
    """Every payment given back whole, and some money did come back. The payments that count only
    (`RELEVANT_PAYMENT_STATUSES`); none = nothing was refunded."""
    return any((p.transaction_amount_refunded or 0) > 0 for p in payments) and all(
        p.transaction_amount is not None
        and p.transaction_amount_refunded is not None
        and Decimal(str(p.transaction_amount_refunded)) >= Decimal(str(p.transaction_amount))
        for p in payments
    )


def situacion_de_venta(
    *,
    estado_orden: Optional[str],
    cubierta_por_ml: Optional[bool],
    reembolsada_entera: bool,
    estado_envio: Optional[str],
) -> SituacionVenta:
    """What one order is. A cancellation ML covered is a sale (the money stayed) and a partial refund left something
    with the buyer. Of the rest, a delivered one can only be cancelled through a claim: it is a return, and what it
    cost us counts; one that never got there counts nothing."""
    if estado_orden != CANCELADA or cubierta_por_ml is True or not reembolsada_entera:
        return SituacionVenta.OTRA
    return SituacionVenta.DEVUELTA if estado_envio == ENTREGADO else SituacionVenta.CANCELADA_SIN_ENTREGAR


def fecha_visita_ml(raw_shipment: Any) -> Optional[str]:
    """When ML says they first went to the buyer's home, as ML writes it; None = no visit, or no history yet."""
    historial = raw_shipment.get("status_history") if isinstance(raw_shipment, dict) else None
    fecha = historial.get("date_first_visit") if isinstance(historial, dict) else None
    return str(fecha) if fecha else None


@dataclass(frozen=True)
class EnvioFlexCancelado:
    visita_ml: Optional[str]
    # What a person decided; None = nobody.
    decision: Optional[bool]

    @property
    def se_cobra(self) -> bool:
        """They went to the buyer's home, so our logistics charges the shipment."""
        return self.decision if self.decision is not None else self.visita_ml is not None


@dataclass(frozen=True)
class EnvioSinEntregar:
    envio: Any
    ordenes: List[Any]


def envios_cancelados_sin_entregar(db: Session, shipping_ids: Iterable[Optional[int]]) -> Dict[int, EnvioSinEntregar]:
    """The shipments of `shipping_ids` that are Flex, whose orders are ALL cancelled and that ML does not have as
    delivered: where the PARCEL is, whatever happened with the money. Bulk, and one query when none is cancelled."""
    ids = sorted({s for s in shipping_ids if s is not None})
    if not ids:
        return {}
    # The members come from the DATABASE, not from the caller's page.
    ordenes: Dict[int, List[Any]] = {}
    for orden in db.query(
        MlOrdersOps.order_id, MlOrdersOps.shipping_id, MlOrdersOps.status, MlOrdersOps.covered_by_marketplace
    ).filter(MlOrdersOps.shipping_id.in_(ids)):
        ordenes.setdefault(orden.shipping_id, []).append(orden)
    ordenes = {sid: filas for sid, filas in ordenes.items() if all(o.status == CANCELADA for o in filas)}
    if not ordenes:
        return {}
    envios = db.query(MlShipmentOps.shipment_id, MlShipmentOps.status, MlShipmentOps.raw_shipment).filter(
        MlShipmentOps.shipment_id.in_(sorted(ordenes)),
        MlShipmentOps.logistic_type == MODO_SELF_SERVICE,
        MlShipmentOps.status.is_distinct_from(ENTREGADO),
    )
    return {envio.shipment_id: EnvioSinEntregar(envio, ordenes[envio.shipment_id]) for envio in envios}


def envios_flex_cancelados(db: Session, shipping_ids: Iterable[Optional[int]]) -> Dict[int, EnvioFlexCancelado]:
    """`envios_cancelados_sin_entregar` whose money was all given back: what counts nothing. One live order in the
    shipment and the trip was needed anyway: it is not here."""
    sin_entregar = envios_cancelados_sin_entregar(db, shipping_ids)
    if not sin_entregar:
        return {}
    order_ids = [o.order_id for fila in sin_entregar.values() for o in fila.ordenes]
    cubiertas = pagos_cubiertos_por_orden(db, order_ids)
    pagos: Dict[int, List[Any]] = {}
    for pago in db.query(
        MlPaymentOps.order_id, MlPaymentOps.transaction_amount, MlPaymentOps.transaction_amount_refunded
    ).filter(MlPaymentOps.order_id.in_(order_ids), MlPaymentOps.status.in_(RELEVANT_PAYMENT_STATUSES)):
        pagos.setdefault(pago.order_id, []).append(pago)

    en_regla = [
        fila.envio
        for fila in sin_entregar.values()
        if all(
            situacion_de_venta(
                estado_orden=o.status,
                cubierta_por_ml=o.covered_by_marketplace or o.order_id in cubiertas,
                reembolsada_entera=reembolso_entero(pagos.get(o.order_id, [])),
                estado_envio=fila.envio.status,
            )
            is SituacionVenta.CANCELADA_SIN_ENTREGAR
            for o in fila.ordenes
        )
    ]
    decisiones = dict(
        db.query(EtiquetaEnvio.shipping_id, EtiquetaEnvio.visita_cobrada)
        .filter(EtiquetaEnvio.shipping_id.in_([str(envio.shipment_id) for envio in en_regla]))
        .all()
    )
    return {
        envio.shipment_id: EnvioFlexCancelado(
            visita_ml=fecha_visita_ml(envio.raw_shipment), decision=decisiones.get(str(envio.shipment_id))
        )
        for envio in en_regla
    }


def cancelados_de_etiquetas(db: Session, *filtros: Any) -> Dict[str, EnvioFlexCancelado]:
    """The same, for the labels of Envíos Flex that match `filtros` (conditions on `EtiquetaEnvio`), by the label's
    own `shipping_id`. It starts from the cancelled orders: they are few, the labels are not."""
    candidatos = (
        db.query(MlOrdersOps.shipping_id)
        .join(EtiquetaEnvio, EtiquetaEnvio.shipping_id == cast(MlOrdersOps.shipping_id, String))
        .filter(MlOrdersOps.status == CANCELADA, *filtros)
        .distinct()
    )
    return {str(sid): envio for sid, envio in envios_flex_cancelados(db, [sid for (sid,) in candidatos]).items()}
