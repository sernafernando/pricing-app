"""Which cancelled parcels left the depot and were not delivered.

- One of ML: Flex, every order of the shipment cancelled, not delivered (`flex_cancelado`, the one place that says it),
  and it left: we scanned it, or ML has a date it was shipped or visited.
- One of a venta por fuera: the sale is annulled and its shipment had already left (`sale_shipments`).

Only our scan (`exit == "scan"`) says it was put in a messenger's box, not that the messenger took it: it may be in the
depot, and the screen shows those apart (owner: "que queden como con un filtro distinto").

It is expected since the later of the day it left and the day it was cancelled. Before `START` nobody wrote down what
came back, so those are only shown (owner: "podemos estar mostrando datos falsos").
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, String, cast, func, or_, select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.cancelled_parcel_mark import COVERED, INVOICED, RETURNED, CancelledParcelMark
from app.models.document_message import EVENT, DocumentMessage
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_envio_logistica_historial import EtiquetaEnvioLogisticaHistorial
from app.models.ml_orders_ops import MlOrdersOps, MlShipmentOps
from app.models.operador import Operador
from app.models.venta_pedido import ANULADO, EVENTO_ANULADA, VentaPedido
from app.services.document_history import SALES_ORDER
from app.services.ml_orders_ingestion.mode_resolution import MODO_SELF_SERVICE
from app.services.ml_ventas_desglose.flex_cancelado import CANCELADA, ENTREGADO, envios_cancelados_sin_entregar

ZONE = ZoneInfo(BUSINESS_TIMEZONE)
# Owner, 30/12: "haría de esta semana en adelante".
START = datetime(2026, 12, 28, tzinfo=ZONE)
# No date we can read: with the old ones, which are only information.
_NOBODY_KNOWS = datetime(2000, 1, 1, tzinfo=ZONE)

Exit = Literal["visited", "shipped", "sent", "scan"]
Delivered = Literal["ml", "shipments"]


@dataclass(frozen=True)
class Parcel:
    shipping_id: str
    # The pack or the order of ML; the number of the venta por fuera.
    sale: str
    order_ids: tuple[int, ...]
    sale_id: Optional[int]
    # Who took it. `now_with`: another one it was assigned to after it left.
    carrier_id: Optional[int]
    now_with: Optional[int]
    scanned_by: Optional[str]
    left_at: Optional[datetime]
    cancelled_at: Optional[datetime]
    exit: Exit
    # Who says it was delivered in the end. Only of those already charged: see `find`.
    delivered: Optional[Delivered]
    # What `etiquetas_envio` says.
    returned_at: Optional[datetime]
    returned_by_id: Optional[int]
    is_returned: bool

    @property
    def since(self) -> datetime:
        return max((d for d in (self.left_at, self.cancelled_at) if d is not None), default=_NOBODY_KNOWS)

    @property
    def is_old(self) -> bool:
        return self.since < START

    def days(self, now: datetime) -> int:
        return (now.astimezone(ZONE).date() - self.since.astimezone(ZONE).date()).days


def is_number(text: str) -> bool:
    """Of a shipment of ML. `isdigit` alone takes digits that are not 0-9."""
    return text.isascii() and text.isdigit() and len(text) <= 18


def find(
    db: Session,
    only: Optional[Collection[str]] = None,
    *,
    returned: Optional[bool] = None,
    delivered: bool = False,
) -> list[Parcel]:
    """The oldest first. `only`: just those shipments. `returned`: those that came back since `START`, or those that
    did not. `delivered`: with those delivered in the end that the messenger was invoiced for, or paid: they do not have
    to come back, but money already claimed is never hidden."""
    if only is not None and not only:
        return []
    found = [*_of_ml(db, only, returned, delivered), *_of_sales(db, only, returned, delivered)]
    return sorted(found, key=lambda p: (p.since, p.shipping_id))


def aware(value: Optional[datetime]) -> Optional[datetime]:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _came_back(shipping_id: ColumnElement[str], returned: Optional[bool]) -> list[ColumnElement[bool]]:
    if returned is None:
        return []
    marked = shipping_id.in_(
        select(CancelledParcelMark.shipping_id).where(
            CancelledParcelMark.kind == RETURNED, CancelledParcelMark.undone_at.is_(None)
        )
    )
    if returned:
        return [or_(marked, EtiquetaEnvio.retornado.is_(True) & (EtiquetaEnvio.retornado_at >= START))]
    return [~marked, EtiquetaEnvio.retornado.is_not(True)]


def _not_delivered(
    shipping_id: ColumnElement[str], status: ColumnElement[Optional[str]], delivered: bool
) -> ColumnElement[bool]:
    out = status.is_distinct_from(ENTREGADO)
    if not delivered:
        return out
    charged = select(CancelledParcelMark.shipping_id).where(
        CancelledParcelMark.kind.in_([INVOICED, COVERED]), CancelledParcelMark.undone_at.is_(None)
    )
    return or_(out, shipping_id.in_(charged))


# --- ML ------------------------------------------------------------------------------------------------------------


def _date(column: ColumnElement, *path: str) -> ColumnElement[Optional[str]]:
    return column[path].as_string()


def _of_ml(db: Session, only: Optional[Collection[str]], returned: Optional[bool], delivered: bool) -> list[Parcel]:
    raw = MlShipmentOps.raw_shipment
    shipped, visited, cancelled, not_delivered = (
        _date(raw, "status_history", name)
        for name in ("date_shipped", "date_first_visit", "date_cancelled", "date_not_delivered")
    )
    shipping_id = cast(MlShipmentOps.shipment_id, String)
    query = (
        select(
            MlShipmentOps.shipment_id,
            MlShipmentOps.status.label("status"),
            MlOrdersOps.order_id,
            MlOrdersOps.pack_id,
            _date(MlOrdersOps.raw_order, "cancel_detail", "date").label("order_cancelled"),
            shipped.label("shipped"),
            visited.label("visited"),
            cancelled.label("cancelled"),
            not_delivered.label("not_delivered"),
            EtiquetaEnvio,
            Operador.nombre.label("operator"),
        )
        .join(MlOrdersOps, MlOrdersOps.shipping_id == MlShipmentOps.shipment_id)
        .outerjoin(EtiquetaEnvio, EtiquetaEnvio.shipping_id == shipping_id)
        .outerjoin(Operador, Operador.id == EtiquetaEnvio.pistoleado_operador_id)
        .where(
            MlOrdersOps.status == CANCELADA,
            MlShipmentOps.logistic_type == MODO_SELF_SERVICE,
            _not_delivered(shipping_id, MlShipmentOps.status, delivered),
            or_(EtiquetaEnvio.pistoleado_at.is_not(None), shipped.is_not(None), visited.is_not(None)),
            *_came_back(shipping_id, returned),
        )
        .order_by(MlOrdersOps.order_id)
    )
    if only is not None:
        ids = [int(i) for i in only if is_number(i)]
        if not ids:
            return []
        query = query.where(MlShipmentOps.shipment_id.in_(ids))
    rows: dict[int, list] = {}
    for row in db.execute(query):
        rows.setdefault(row.shipment_id, []).append(row)
    # An order of the shipment still alive, and it has to be delivered.
    cancelled_out = envios_cancelados_sin_entregar(db, rows)
    out = [i for i, of in rows.items() if i in cancelled_out or of[0].status == ENTREGADO]
    carriers = _carriers(db, [rows[i][0].EtiquetaEnvio for i in out])
    return [_parcel_of_ml(rows[i], carriers) for i in out]


def _parcel_of_ml(rows: list, carriers: dict[str, tuple[Optional[int], Optional[int]]]) -> Parcel:
    first = rows[0]
    label = first.EtiquetaEnvio
    shipped, visited = _moment(first.shipped), _moment(first.visited)
    # The shipment is free to come back when its last order is cancelled.
    cancelled = [d for d in (_moment(row.order_cancelled) for row in rows) if d is not None]
    scanned = aware(label.pistoleado_at) if label else None
    packs = {row.pack_id for row in rows}
    pack = packs.pop() if len(packs) == 1 else None
    return Parcel(
        shipping_id=str(first.shipment_id),
        sale=str(pack) if pack else ", ".join(str(row.order_id) for row in rows),
        order_ids=tuple(row.order_id for row in rows),
        sale_id=None,
        **_of_label(label, first.operator, carriers),
        left_at=scanned or shipped or visited,
        cancelled_at=max(cancelled, default=None) or _moment(first.cancelled) or _moment(first.not_delivered),
        exit="visited" if visited else "shipped" if shipped else "scan",
        delivered="ml" if first.status == ENTREGADO else None,
    )


def _moment(value: Optional[str]) -> Optional[datetime]:
    try:
        return aware(datetime.fromisoformat(value)) if value else None
    except ValueError:
        return None


# --- Ventas por fuera ----------------------------------------------------------------------------------------------


def _of_sales(db: Session, only: Optional[Collection[str]], returned: Optional[bool], delivered: bool) -> list[Parcel]:
    annulled = (
        select(func.max(DocumentMessage.created_at))
        .where(
            DocumentMessage.document_kind == SALES_ORDER,
            DocumentMessage.document_id == VentaPedido.id,
            DocumentMessage.kind == EVENT,
            DocumentMessage.body.startswith(EVENTO_ANULADA),
        )
        .scalar_subquery()
    )
    query = (
        select(EtiquetaEnvio, Operador.nombre, func.coalesce(annulled, VentaPedido.actualizado_el))
        .join(VentaPedido, VentaPedido.id == EtiquetaEnvio.sale_order_id)
        .outerjoin(Operador, Operador.id == EtiquetaEnvio.pistoleado_operador_id)
        .where(
            VentaPedido.estado == ANULADO,
            _not_delivered(EtiquetaEnvio.shipping_id, EtiquetaEnvio.manual_status, delivered),
            or_(
                EtiquetaEnvio.pistoleado_at.is_not(None),
                EtiquetaEnvio.pistoleado_bultos.is_not(None),
                EtiquetaEnvio.manual_status.in_(["shipped", ENTREGADO]),
            ),
            *_came_back(EtiquetaEnvio.shipping_id, returned),
        )
    )
    if only is not None:
        query = query.where(EtiquetaEnvio.shipping_id.in_(only))
    rows = db.execute(query).all()
    carriers = _carriers(db, [label for label, _, _ in rows])
    return [
        Parcel(
            shipping_id=label.shipping_id,
            sale=f"por fuera N° {label.sale_order_id}",
            order_ids=(),
            sale_id=label.sale_order_id,
            **_of_label(label, operator, carriers),
            left_at=aware(label.pistoleado_at),
            cancelled_at=aware(cancelled_at),
            exit="scan" if label.manual_status not in ("shipped", ENTREGADO) else "sent",
            delivered="shipments" if label.manual_status == ENTREGADO else None,
        )
        for label, operator, cancelled_at in rows
    ]


# --- The label -----------------------------------------------------------------------------------------------------


def _of_label(
    label: Optional[EtiquetaEnvio], operator: Optional[str], carriers: dict[str, tuple[Optional[int], Optional[int]]]
) -> dict:
    took, now_with = carriers[label.shipping_id] if label else (None, None)
    return {
        "carrier_id": took,
        "now_with": now_with,
        "scanned_by": operator,
        "returned_at": aware(label.retornado_at) if label else None,
        "returned_by_id": label.retornado_usuario_id if label else None,
        "is_returned": bool(label and label.retornado),
    }


def _carriers(db: Session, labels: Iterable[Optional[EtiquetaEnvio]]) -> dict[str, tuple[Optional[int], Optional[int]]]:
    """Who took each one, and who else has it assigned now. The first change after the scan says who had it then."""
    scanned = {label.shipping_id: label for label in labels if label is not None}
    out = {i: (label.logistica_id, None) for i, label in scanned.items()}
    changes = select(EtiquetaEnvioLogisticaHistorial).where(EtiquetaEnvioLogisticaHistorial.shipping_id.in_(scanned))
    seen: set[str] = set()
    for change in db.scalars(changes.order_by(EtiquetaEnvioLogisticaHistorial.id)):
        label = scanned[change.shipping_id]
        if label.pistoleado_at is None or change.shipping_id in seen:
            continue
        if aware(change.cambiado_en) <= aware(label.pistoleado_at):
            continue
        seen.add(change.shipping_id)
        took = change.logistica_anterior_id
        if took is not None and took != label.logistica_id:
            out[change.shipping_id] = (took, label.logistica_id)
    return out
