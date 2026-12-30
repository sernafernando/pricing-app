"""`JobHandler` Protocol + the explicit handler list (design D6).

PR2 ships this registry EMPTY on purpose: the runtime (`runtime.py`) is
fully generic and already wired to LISTEN, safety-poll, and schedule
handlers by `interval`/`run_at_local` (via `scheduling.is_due`), but no
concrete job exists yet -- an idle worker with an empty registry is the
whole PR2 deliverable (design Migration/Rollout: infra lands inert before
PR3 registers `order_metrics.drain`). No auto-discovery: a handler only
runs if it is appended here explicitly.
"""

from __future__ import annotations

from datetime import time, timedelta
from typing import List, Optional, Protocol, Tuple

from app.workers.context import JobResult, WorkerContext
from app.workers.handlers.anura_llamadas import sync as _anura_llamadas
from app.workers.handlers.combos_sync import sync as _combos_sync
from app.workers.handlers.item_taxes_sync import sync as _item_taxes_sync
from app.workers.handlers.mail_idle import idle_handler as _mail_idle
from app.workers.handlers.mail_sync import sync as _mail_sync
from app.workers.handlers.compras_factura_cargada import (
    factura_cargada_alerts as _compras_factura_cargada_alerts,
)
from app.workers.handlers.mercadopago_informes import informes as _mercadopago_informes
from app.workers.handlers.mercadopago_releases import releases as _mercadopago_releases
from app.workers.handlers.ml_claims import reader as _ml_claims_reader
from app.workers.handlers.ml_notices_watch import watch as _ml_notices_watch
from app.workers.handlers.ml_orders_quarantine import quarantine_retry as _ml_orders_quarantine_retry
from app.workers.handlers.ml_shipments_refresh import refresh_open as _ml_shipments_refresh_open
from app.workers.handlers.odoo_sync import reconcile as _odoo_reconcile
from app.workers.handlers.odoo_sync import sync_usuario as _odoo_sync_usuario
from app.workers.handlers.order_metrics import divergence as _order_metrics_divergence
from app.workers.handlers.order_metrics import drain as _order_metrics_drain
from app.workers.handlers.order_metrics import reconcile as _order_metrics_reconcile
from app.workers.handlers.padron_arca import handler as _padron_arca
from app.workers.handlers.preparacion_copias import handler as _preparacion_copias
from app.workers.handlers.producto_specs_nuevos import nuevos as _producto_specs_nuevos
from app.workers.handlers.producto_specs_preload import preload as _producto_specs_preload
from app.workers.handlers.odoo_clientes import handler as _odoo_clientes
from app.workers.handlers.odoo_clientes_carga import handler as _odoo_clientes_carga
from app.workers.handlers.odoo_invoices import handler as _odoo_invoices
from app.workers.handlers.odoo_cumpleanos import odoo_cumpleanos as _odoo_cumpleanos
from app.workers.handlers.odoo_messages import handler as _odoo_messages
from app.workers.handlers.odoo_on_choice import handler as _odoo_on_choice
from app.workers.handlers.odoo_productos import handler as _odoo_productos
from app.workers.handlers.rrhh_horas_extras import horas_extras as _rrhh_horas_extras
from app.workers.handlers.scheduled_jobs_watch import watch as _scheduled_jobs_watch
from app.workers.handlers.sell_drain import drain as _sell_drain
from app.workers.handlers.sell_in_bono import bono as _sell_in_bono
from app.workers.handlers.sell_out_drain import drain as _sell_out_drain
from app.workers.handlers.tienda_nube_orders import orders as _tienda_nube_orders
from app.workers.handlers.tienda_nube_sync import sync as _tienda_nube_sync
from app.workers.handlers.tn_pedidos_gbp import handler as _tn_pedidos_gbp
from app.workers.handlers.tn_pedidos_sombra import handler as _tn_pedidos_sombra
from app.workers.handlers.tn_vinculaciones import handler as _tn_vinculaciones
from app.workers.handlers.tn_vinculaciones_push import handler as _tn_vinculaciones_push
from app.workers.handlers.tn_vinculaciones_revision import handler as _tn_vinculaciones_revision
from app.workers.handlers.tp_cost_fill import fill as _tp_cost_fill
from app.workers.handlers.ventas_fuera_envios import envios as _ventas_fuera_envios
from app.workers.handlers.ventas_fuera_gbp_vivo import vivo as _ventas_fuera_gbp_vivo
from app.workers.handlers.web_transferencia_recalc import web_transferencia_recalc as _web_transferencia_recalc
from app.workers.handlers.whatsapp_media_prefetch import prefetch as _whatsapp_media_prefetch
from app.workers.handlers.whatsapp_reconcile import reconcile as _whatsapp_reconcile


class JobHandler(Protocol):
    """One schedulable/notifiable unit of worker work (design D6)."""

    name: str
    """Unique key, also the `worker_job_state.name` row this handler's
    schedule/liveness state is persisted under (e.g. `'order_metrics.drain'`)."""

    channels: Tuple[str, ...]
    """LISTEN channel names that wake this handler. `()` = schedule-only
    (e.g. `order_metrics.reconcile`, `order_metrics.divergence`)."""

    interval: Optional[timedelta]
    """Periodic schedule (e.g. every 10 minutes). `None` if not interval-based."""

    run_at_local: Optional[time]
    """Daily wall-clock slot in `scheduling.ARGENTINA_TZ`. `None` if not
    daily-scheduled."""

    def run(self, ctx: WorkerContext) -> JobResult:
        """Must use short `get_background_db()` blocks (never hold a Session
        across the whole call) and respect `ctx.deadline` by yielding between
        batches, per design D4/D5."""
        ...


# Explicit, ordered list -- no auto-discovery. PR3 appends
# `order_metrics.drain`; PR6 appends `order_metrics.reconcile` and
# `order_metrics.divergence`.
# metricas-ml-tplink-mode P2 appends `tp_cost.fill` (notify-driven, like the drain).
# sell-in-sell-out T4 appends `sell.drain` (notify-driven); since T5 it recomputes the sell-in allocation.
# combos-propios C1 appends `combos.sync` (every 30 minutes; replaces the ERP cron for combos).
# rrhh-horas-extras appends `rrhh.horas_extras` (daily 03:30; replaces the never-installed HE crontab entry).
# remove-ml-divergences appends `ml_orders.quarantine_retry` (notify-driven; retries failed ML order writes).
# sell-in-sell-out T3c-3 appends `sell_in.bono` (notify-driven; applies brand bonuses to invoiced purchases).
# sell-in-sell-out T7 S3 appends `sell_out.drain` (notify-driven; rebuilds the queued sell-out campaigns).
# compras-oc-facturas-alertas appends `compras.factura_cargada_alerts` (every 1 min; replaces crontab).
# abm-specs-productos T1 appends `producto_specs.preload` (daily 05:15; also the initial backfill).
# abm-productos T6 appends `tienda_nube.sync` (every 15 min, 06-21 h; replaces the TN catalog crontab line).
# tn-ventas-directo PR 1 appends `tienda_nube.orders` (every 10 min, all day; TN orders from the TN API, no ERP).
# web-transf-congruente appends `web_transf.recalc` (notify-driven + every 5 min; web prices follow the dollar).
# waha-etapa1 PR1 appends `whatsapp.reconcile` (own thread, every 5 min; GET-only WAHA poll, no cron).
# anura-etapa1 appends `anura.llamadas` (every 5 min, own thread; Anura call history, no cron).
# waha-bandeja B3c appends `whatsapp.media_prefetch` (own thread, every 2 min; new messages' media into the cache).
# metricas-fuera-gbp-en-vivo appends `ventas_fuera.gbp_vivo` (every 5 min; por fuera operations live from GBP).
# odoo P2 appends `odoo_sync_usuario` (notify-driven + every 1 min) and `odoo_reconcile` (daily 03:20).
# L-cumple appends `odoo.cumpleanos` (notify-driven + daily 03:25; birthday events in Odoo as the system operator).
# cargador-clientes PR3 appends `odoo.clientes` (notify-driven + every 1 min; Odoo partners of new customers, retried).
# tn-vinculaciones T1 appends `tienda_nube.vinculaciones` (every hour; GBP's TN links into tn_vinculos_variante).
# tn-vinculaciones T3 appends `tienda_nube.vinculaciones_push` (every 1 min since the push outbox: drains
# tn_push_pendiente; pilot price/stock: shadow log, pushes only with TN_PUSH_PILOTO_HABILITADO) and
# `tienda_nube.vinculaciones_revision` (daily 03:00; enqueues every linked item for that drain).
# etiquetas-ml-impresas appends `ml_shipments.refresh_open` (every 2 min: re-reads open ML shipments from ML).
# tn-pedidos-sombra appends `tienda_nube.orders_shadow` (every 10 min; the GBP order Pricing would send for each TN order,
# compared with GBP's own; writes only tn_order_gbp, nothing to GBP or TN).
# tn-pedidos-gbp appends `tienda_nube.orders_gbp` (every 5 min; creates the shadow's orders in GBP, only while the switch
# of the "Pedidos" tab is ON; OFF makes no GBP call).
# padron-propio-arca appends `padron.arca` (every 2 min, 01-06 h; ARCA's tax data of the active partners into
# partner_tax_status, only while its switch in Administración → Impuestos is ON).
# odoo-roadmap P3 appends `odoo.productos` (every 30 min; Pricing products into Odoo, only after the first full load).
# crons-al-worker appends `item_taxes.sync` (own thread; 04:00 and hourly 06-21 h; replaces its two crontab lines).
# odoo-roadmap P5 appends `odoo.clientes_carga` (what changed in the customers into Odoo, only after the first full load).
# odoo-roadmap P6 appends `odoo.invoices` (own thread, every 5 s; sends the invoices of Venta por fuera to Odoo).
# odoo-roadmap H appends `odoo.on_choice` (own thread, every 5 s; what is chosen in a sale into Odoo; off by a switch).
# odoo-roadmap P6 appends `odoo.messages` (own thread, every minute; the messages of an invoiced sale into Odoo).
# ventas-fuera-costo-envio appends `ventas_fuera.envios` (every 10 min; the real shipping cost of sales that charge none).
# preparacion-copia-etiquetas appends `preparacion.copias_etiquetas` (daily 04:10; deletes the old label copies).
# mcp-mercadopago appends `mercadopago.informes` (own thread, every minute; the reports of transfers users ask for).
# abm-variantes appends `producto_specs.nuevos` (every 10 min; the specs of notebooks just created in the ERP).
# mcp-mercadopago appends `mercadopago.releases` (own thread, every 5 min; the copy of what Mercado Pago will release).
# rma-claims-reader appends `ml_claims.read` (own thread, every minute; every ML claim read whole into RMA's table).
REGISTRY: List[JobHandler] = [
    _order_metrics_drain,
    _order_metrics_reconcile,
    _order_metrics_divergence,
    _tp_cost_fill,
    _sell_drain,
    _combos_sync,
    _rrhh_horas_extras,
    _ml_orders_quarantine_retry,
    _sell_in_bono,
    _sell_out_drain,
    _compras_factura_cargada_alerts,
    _producto_specs_preload,
    _tienda_nube_sync,
    _tienda_nube_orders,
    _web_transferencia_recalc,
    _whatsapp_reconcile,
    _anura_llamadas,
    _ventas_fuera_gbp_vivo,
    _whatsapp_media_prefetch,
    _odoo_sync_usuario,
    _odoo_reconcile,
    _odoo_cumpleanos,
    _mail_sync,
    _odoo_clientes,
    _mail_idle,
    _tn_vinculaciones,
    _tn_vinculaciones_push,
    _tn_vinculaciones_revision,
    _ml_shipments_refresh_open,
    _tn_pedidos_sombra,
    _tn_pedidos_gbp,
    _padron_arca,
    _odoo_productos,
    _odoo_clientes_carga,
    _item_taxes_sync,
    _scheduled_jobs_watch,
    _odoo_invoices,
    _odoo_messages,
    _ventas_fuera_envios,
    _preparacion_copias,
    _mercadopago_informes,
    _producto_specs_nuevos,
    _odoo_on_choice,
    _mercadopago_releases,
    _ml_claims_reader,
    _ml_notices_watch,
]

# The ML publications store runs in its OWN process (`pricing-worker-ml.service`,
# `--registry ml_publications`, design D1): its handlers sleep for ML pacing and must
# never delay `order_metrics.drain`. A separate explicit list, never merged into REGISTRY.
#
# Resolved lazily (PEP 562) so the sales worker, which imports this module, never imports the ML
# handlers: an import failure there must not take `pricing-worker` down with it.
_ml_publications_registry: Optional[List[JobHandler]] = None

# The old cron lines run in a third process (`pricing-worker-jobs.service`, `--registry scheduled_jobs`):
# `SCHEDULED_JOBS_REGISTRY` below, also lazy and never merged into REGISTRY.


def __getattr__(name: str) -> List[JobHandler]:
    global _ml_publications_registry
    if name == "ML_PUBLICATIONS_REGISTRY":
        if _ml_publications_registry is None:
            from app.workers.handlers.gestion_full_inbound import inbound as gestion_full_inbound
            from app.workers.handlers.gestion_full_reconcile import reconcile as gestion_full_reconcile
            from app.workers.handlers.ml_ads import ads
            from app.workers.handlers.ml_billing import billing
            from app.workers.handlers.ml_order_discounts import discounts
            from app.workers.handlers.ml_coupon_campaigns import coupon_campaigns
            from app.workers.handlers.catalog_competition_refresh import catalog_competition_refresh
            from app.workers.handlers.clasica_auto_delete import auto_delete as clasica_auto_delete
            from app.workers.handlers.ml_hay_mejores import boundaries as hay_mejores_boundaries
            from app.workers.handlers.ml_promo_refresh import promo_refresh
            from app.workers.handlers.ml_publications import (
                core_first,
                freshness,
                intake,
                missed_feeds,
                refresh,
                relink,
                scan,
                sweep,
                verify,
            )
            from app.workers.handlers.promo_price_recompute import recompute as promo_price_recompute
            from app.workers.handlers.promo_refresh import promo_write_refresh
            from app.workers.handlers.publicacion_repair import envio_repair, sku_repair
            from app.workers.handlers.stock_snapshot import snapshot as stock_snapshot

            _ml_publications_registry = [
                refresh,
                intake,
                relink,
                scan,
                missed_feeds,
                sweep,
                verify,
                promo_refresh,
                ads,
                # promo-write-refresh P2: the ~60 s follow-up refresh after a promo write (was an unscheduled script).
                promo_write_refresh,
                # ml-sync-pipeline S5: the per-minute freshness check (no ML call).
                freshness,
                billing,
                # ml-ads-cupones-display T3a: per-sale discounts (coupons) of the sales paid with one.
                discounts,
                # ml-coupon-campaigns S2: hourly copy of ML's seller coupon campaigns for the Cupones tab.
                coupon_campaigns,
                # Gestión Full Target: Sat–Sun drip of INBOUND_RECEPTION snapshots.
                gestion_full_inbound,
                # Gestión Full envíos: every 3h reconcile open inbound_ids.
                gestion_full_reconcile,
                # hay_mejores → catalog competition snapshot refresh (path 1).
                catalog_competition_refresh,
                # pubml-promo-mejor S3: re-runs the hay_mejores flag when a candidate's start/finish date passes.
                hay_mejores_boundaries,
                # ml-freshness S1c: item cores of a notification burst read ahead of the sub-resources (own thread;
                # registered before the repair ticks, which stay last).
                core_first,
                # promo-ml-precio-inmediato T1: recomputes the promo price columns ml-webhook just reported
                # (own thread, so its place in this list does not delay it; registered before the repair ticks).
                promo_price_recompute,
                # auditoria-stock-rotacion: the daily stock photo the Auditoría de stock's Rotación averages (daily
                # 06:00 in the drain pass; reads the ML store's Full, so it lives in this process, never in REGISTRY;
                # registered before the repair ticks, which stay last).
                stock_snapshot,
                # clasica-auto-delete: the daily automatic Clásica price deletion (06:30, after the stock photo it
                # reads; reads the ML store's publications, no ML call; registered before the repair ticks).
                clasica_auto_delete,
                # publicaciones-repair: conditional envio/sku ticks under the shared Pacer.
                envio_repair,
                sku_repair,
            ]
        return _ml_publications_registry
    if name == "SCHEDULED_JOBS_REGISTRY":
        from app.workers.scheduled.runner import run_scheduled_jobs

        return [run_scheduled_jobs]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
