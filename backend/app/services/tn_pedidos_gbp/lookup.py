"""GBP's orders of TN orders, read LIVE from GBP (tn-pedidos-gbp S4): the check that keeps an order from being created
twice. Never Pricing's mirror of GBP's order tables, which lags behind GBP.

It reads `scriptSaleOrderHeader` (the same gbp-parser read the order sync uses) for the given dates and keeps every
order whose internal annotation or observation 1 carries a TN marker `Orden: <number>  (<tn order id>)`: GBP's TN
module writes the annotation; Pricing writes the marker in observation 1 at creation (before the annotation call, so a
crash between the two still leaves it findable) and then the same annotation. Any order of any user counts: an order
GBP's module made for that TN order is as much a duplicate as one Pricing made. Each order comes with its current state
(`ssos_id`), which the follow-ups read before moving it.

Review #2829 B1: gbp-parser answers HTTP 200 with `[{"error": ...}]` (a SOAP fault, an expired token) or
`[{"raw": ...}]` (an answer it cannot parse). Any row that is not one of GBP's orders makes the read fail
(`LecturaGbpInvalida`), so it is never read as "GBP has no orders" (which would send duplicates). `[]` is no orders.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from app.services.erp_worker_client import ERPWorkerClient
from app.services.tn_pedidos_sombra.gbp_lookup import GBP_TZ, tn_id_of

logger = logging.getLogger(__name__)

MARCA = "Orden:"
_ANOTACION = ("soh_internalAnnotation", "soh_internalannotation")


class LecturaGbpInvalida(ValueError):
    """The read answered something that is not GBP's orders: nothing is sent on it."""


class EnGbp(NamedTuple):
    soh_id: int
    ssos_id: int | None  # the order's current state; None when GBP did not say
    anotado: bool  # the TN marker is in the internal annotation (not only in observation 1)


Fetch = Callable[[str, dict[str, Any]], Awaitable[list[dict[str, Any]]]]


def _tn_id(fila: dict[str, Any], campos: tuple[str, ...]) -> int | None:
    for campo in campos:
        texto = fila.get(campo)
        if isinstance(texto, str) and MARCA in texto:
            tn_id = tn_id_of(texto)
            if tn_id is not None:
                return tn_id
    return None


def _entero(valor: Any) -> int | None:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


async def pedidos_en_gbp(desde: datetime, hasta: datetime, fetch: Fetch | None = None) -> dict[int, EnGbp]:
    """`{tn order id: EnGbp}` of the GBP orders created between those days (GBP's local dates, both included plus one
    day of margin each side). Raises when the read fails or answers anything but GBP's orders: the caller must then send
    nothing."""
    leer = fetch or ERPWorkerClient()._fetch
    desde_local = (desde.astimezone(GBP_TZ) - timedelta(days=1)).date()
    hasta_local = (hasta.astimezone(GBP_TZ) + timedelta(days=1)).date()
    filas = await leer(
        "scriptSaleOrderHeader", {"fromDate": desde_local.isoformat(), "toDate": hasta_local.isoformat()}
    )
    if not isinstance(filas, list):
        raise LecturaGbpInvalida("scriptSaleOrderHeader no devolvió una lista")
    encontrados: dict[int, EnGbp] = {}
    for fila in filas:
        if not isinstance(fila, dict) or "error" in fila or "raw" in fila:
            raise LecturaGbpInvalida("gbp-parser no devolvió pedidos de GBP")
        soh_id = _entero(fila.get("soh_id"))
        if soh_id is None:
            raise LecturaGbpInvalida("un pedido de GBP sin soh_id")
        tn_id = _tn_id(fila, (*_ANOTACION, "soh_observation1"))
        if tn_id is None:
            continue
        pedido = EnGbp(soh_id, _entero(fila.get("ssos_id")), _tn_id(fila, _ANOTACION) is not None)
        previo = encontrados.get(tn_id)
        if previo is not None:
            # A person deletes the extra one; the highest is the one followed meanwhile.
            logger.warning(
                "tn_pedidos_gbp: TN order %s has two GBP orders (soh_id %s and %s)", tn_id, previo.soh_id, soh_id
            )
            if previo.soh_id > soh_id:
                continue
        encontrados[tn_id] = pedido
    return encontrados
