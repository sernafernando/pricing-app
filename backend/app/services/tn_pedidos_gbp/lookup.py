"""GBP's orders of TN orders, read LIVE from GBP (tn-pedidos-gbp S4): the check that keeps an order from being created
twice. Never Pricing's mirror of GBP's order tables, which lags behind GBP.

It reads `scriptSaleOrderHeader` (the same gbp-parser read the order sync uses) for the given dates and keeps every
order whose internal annotation or observation 1 carries a TN marker `Orden: <number>  (<tn order id>)`: GBP's TN
module writes the annotation; Pricing writes the marker in observation 1 at creation (before the annotation call, so a
crash between the two still leaves it findable) and then the same annotation. Any order of any user counts: an order
GBP's module made for that TN order is as much a duplicate as one Pricing made.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from app.services.erp_worker_client import ERPWorkerClient
from app.services.tn_pedidos_sombra.gbp_lookup import GBP_TZ, tn_id_of

MARCA = "Orden:"

Fetch = Callable[[str, dict[str, Any]], Awaitable[list[dict[str, Any]]]]


def _tn_id(fila: dict[str, Any]) -> int | None:
    for campo in ("soh_internalAnnotation", "soh_internalannotation", "soh_observation1"):
        texto = fila.get(campo)
        if isinstance(texto, str) and MARCA in texto:
            tn_id = tn_id_of(texto)
            if tn_id is not None:
                return tn_id
    return None


async def pedidos_en_gbp(desde: datetime, hasta: datetime, fetch: Fetch | None = None) -> dict[int, int]:
    """`{tn order id: soh_id}` of the GBP orders created between those days (GBP's local dates, both included plus one
    day of margin each side). Raises when the read fails: the caller must then send nothing."""
    leer = fetch or ERPWorkerClient()._fetch
    desde_local = (desde.astimezone(GBP_TZ) - timedelta(days=1)).date()
    hasta_local = (hasta.astimezone(GBP_TZ) + timedelta(days=1)).date()
    filas = await leer(
        "scriptSaleOrderHeader", {"fromDate": desde_local.isoformat(), "toDate": hasta_local.isoformat()}
    )
    if not isinstance(filas, list):
        raise ValueError("scriptSaleOrderHeader no devolvió una lista")
    encontrados: dict[int, int] = {}
    for fila in filas:
        if not isinstance(fila, dict):
            continue
        tn_id = _tn_id(fila)
        try:
            soh_id = int(fila.get("soh_id"))
        except (TypeError, ValueError):
            continue
        if tn_id is not None:
            encontrados[tn_id] = max(soh_id, encontrados.get(tn_id, soh_id))
    return encontrados
