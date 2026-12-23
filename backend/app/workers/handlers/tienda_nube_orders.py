"""`tienda_nube.orders` (tn-ventas-directo PR 1): brings Tienda Nube orders straight from the TN Orders API into
`tn_orders` and its child tables. No cron and no ERP/GBP table (owner L59).

Schedule-only, every 10 minutes, all day (orders also come at night). Each run:
- With `tn_orders` empty, fetches the whole store history: that is the backfill (1368 orders since 2025-05-12 on
  2026-11-30, ~7 pages of 200).
- Otherwise fetches the orders TN changed since the newest stored `updated_at` minus `OVERLAP` (a few minutes of
  overlap absorb clock skew and orders committed late on TN's side; re-reading them is a no-op).
- Then links the orders' customers to ours (`tn_clientes_match.vincular_clientes`, L60b): new orders now, unlinked
  ones once a day.
- Then, for the customers just used by an order, the AFIP corrector checks their IVA condition against ARCA and
  corrects it in Pricing only (`clientes_condicion_iva.verificar_clientes_tn`, afip-corrector-pricing).

The fetch (paged HTTP, no database session open) is bounded by `ctx.deadline`. A partial fetch writes NOTHING: TN does
not return the list sorted by `updated_at`, so storing half of it could move the cursor past orders that were never
read. The next interval retries the same window. Webhooks (a later PR, once the owner gives the TN app secret) only
lower the latency; this poll stays as the safety net.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, time, timedelta

from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_background_db
from app.services import afip_service
from app.services.clientes_condicion_iva import verificar_clientes_tn
from app.services.tn_clientes_match import vincular_clientes
from app.services.tn_orders_api import fetch_orders
from app.services.tn_orders_ingestion import latest_tn_updated_at, upsert_orders
from app.workers.context import JobResult, WorkerContext

logger = logging.getLogger(__name__)

OVERLAP = timedelta(minutes=15)
# Under this much time left before `ctx.deadline`, a fetch is not worth starting.
MIN_FETCH_SECONDS = 5


class TiendaNubeOrdersHandler:
    """`JobHandler` for `tienda_nube.orders`."""

    name = "tienda_nube.orders"
    channels: tuple[str, ...] = ()
    interval: timedelta | None = timedelta(minutes=10)
    run_at_local: time | None = None
    # The backfill is the long run: ~7 pages, each bounded by `REQUEST_TIMEOUT_SECONDS` (20 s), plus 429 waits.
    deadline_seconds = 240

    def run(self, ctx: WorkerContext) -> JobResult:
        if (ctx.deadline - datetime.now(UTC)).total_seconds() < MIN_FETCH_SECONDS:
            return JobResult(success=True, detail={"skipped": "deadline"})
        with get_background_db() as db:
            cursor = latest_tn_updated_at(db)
        source = "backfill" if cursor is None else "poll"
        desde = None if cursor is None else cursor - OVERLAP
        try:
            orders, completo = fetch_orders(updated_at_min=desde, deadline=ctx.deadline)
        except Exception as exc:  # TN is outside our control: log, write nothing, retry next interval
            logger.warning("tienda_nube.orders: fetch failed, nothing written: %s", exc)
            return JobResult(success=False, error=f"{type(exc).__name__}: {exc}")
        if not completo:
            logger.warning("tienda_nube.orders: partial %s fetch (%s orders), nothing written", source, len(orders))
            return JobResult(
                success=False,
                detail={"source": source, "recibidas": len(orders)},
                error="fetch parcial: no se guardó nada, el próximo intervalo reintenta",
            )

        with get_background_db() as db:
            detail = upsert_orders(db, orders, source=source)
            db.commit()
        detail = {"source": source, "desde": desde.isoformat() if desde else None, **detail}
        # Customer link (L60b) in its own transaction: a failure here never undoes the orders just stored, and the
        # orders it could not link stay due for the next run.
        try:
            with get_background_db() as db:
                detail["clientes"] = vincular_clientes(db)
                db.commit()
        # A database error or an odd payload in the link step must not mark the run failed: the orders are stored.
        except (SQLAlchemyError, TypeError, ValueError, KeyError, AttributeError) as exc:
            logger.warning("tienda_nube.orders: customer link failed, orders kept: %s", type(exc).__name__)
            detail["clientes_error"] = type(exc).__name__
        # AFIP corrector (on use) in its own transactions too: ARCA or a database error never fails the run, and a
        # customer it could not check stays due for the next one.
        try:
            detail["condicion_iva"] = asyncio.run(_verificar_condicion_iva(ctx.deadline))
        except (
            SQLAlchemyError,
            afip_service.AfipServiceError,
            RuntimeError,
            TypeError,
            ValueError,
            KeyError,
            AttributeError,
        ) as exc:
            logger.warning("tienda_nube.orders: AFIP corrector failed, nothing corrected: %s", type(exc).__name__)
            detail["condicion_iva_error"] = type(exc).__name__
        logger.info("tienda_nube.orders: %s", detail)
        return JobResult(success=True, detail=detail)


async def _verificar_condicion_iva(deadline: datetime) -> dict[str, int]:
    """The corrector under this run's own event loop, with its own short sessions (none is open while ARCA
    answers); the shared AFIP HTTP client is closed before the loop ends."""
    try:
        return await verificar_clientes_tn(get_background_db, deadline=deadline)
    finally:
        await afip_service.cerrar_http_client()


orders = TiendaNubeOrdersHandler()
