"""`ML_PUBLICATIONS_REGISTRY` (design D1): a second explicit handler list for the separate
ML worker process. The existing `REGISTRY` must stay exactly as it was."""

from __future__ import annotations

from datetime import time, timedelta

from app.workers import registry
from app.workers.handlers.anura_llamadas import sync as anura_llamadas
from app.workers.handlers import (
    ml_ads,
    ml_billing,
    ml_coupon_campaigns,
    ml_hay_mejores,
    ml_order_discounts,
    ml_publications,
)
from app.workers.handlers.combos_sync import sync as combos_sync
from app.workers.handlers.compras_factura_cargada import factura_cargada_alerts
from app.workers.handlers.item_taxes_sync import sync as item_taxes_sync
from app.workers.handlers.ml_notices_watch import watch as ml_notices_watch
from app.workers.handlers.ml_orders_quarantine import quarantine_retry
from app.workers.handlers.ml_shipments_refresh import refresh_open as ml_shipments_refresh_open
from app.workers.handlers.order_metrics import divergence, drain, reconcile
from app.workers.handlers.padron_arca import handler as padron_arca_handler
from app.workers.handlers.producto_specs_nuevos import nuevos as producto_specs_nuevos
from app.workers.handlers.producto_specs_preload import preload as producto_specs_preload
from app.workers.handlers.tienda_nube_orders import orders as tienda_nube_orders
from app.workers.handlers.tienda_nube_sync import sync as tienda_nube_sync
from app.workers.handlers.tn_pedidos_sombra import handler as tn_pedidos_sombra_handler
from app.workers.handlers.tn_pedidos_gbp import handler as tn_pedidos_gbp_handler
from app.workers.handlers.promo_price_recompute import recompute as promo_price_recompute
from app.workers.handlers.promo_refresh import promo_write_refresh
from app.workers.handlers.publicacion_repair import envio_repair, sku_repair
from app.workers.handlers.stock_snapshot import snapshot as stock_snapshot
from app.workers.handlers.clasica_auto_delete import auto_delete as clasica_auto_delete
from app.workers.handlers.rrhh_horas_extras import horas_extras
from app.workers.handlers.scheduled_jobs_watch import watch as scheduled_jobs_watch
from app.workers.handlers.sell_drain import drain as sell_drain
from app.workers.handlers.sell_in_bono import bono as sell_in_bono
from app.workers.handlers.sell_out_drain import drain as sell_out_drain
from app.workers.handlers.odoo_cumpleanos import odoo_cumpleanos
from app.workers.handlers.mercadopago_informes import informes as mercadopago_informes
from app.workers.handlers.mercadopago_releases import releases as mercadopago_releases
from app.workers.handlers.ml_claims import reader as ml_claims_reader
from app.workers.handlers.mail_idle import idle_handler as mail_idle
from app.workers.handlers.mail_sync import sync as mail_sync
from app.workers.handlers.tp_cost_fill import fill as tp_cost_fill
from app.workers.handlers.ventas_fuera_envios import envios as ventas_fuera_envios
from app.workers.handlers.ventas_fuera_gbp_vivo import vivo as ventas_fuera_gbp_vivo
from app.workers.handlers import (
    odoo_clientes,
    odoo_clientes_carga,
    odoo_invoices,
    odoo_messages,
    odoo_on_choice,
    preparacion_copias,
    odoo_productos,
    odoo_sync,
)
from app.workers.handlers.tn_vinculaciones import handler as tn_vinculaciones_handler
from app.workers.handlers.tn_vinculaciones_push import handler as tn_vinculaciones_push_handler
from app.workers.handlers.tn_vinculaciones_revision import handler as tn_vinculaciones_revision_handler
from app.workers.handlers.web_transferencia_recalc import web_transferencia_recalc
from app.workers.handlers.whatsapp_media_prefetch import prefetch as whatsapp_media_prefetch
from app.workers.handlers.whatsapp_reconcile import reconcile as whatsapp_reconcile


class TestExistingRegistryIsUntouched:
    def test_main_registry_handlers(self) -> None:
        assert registry.REGISTRY == [
            drain,
            reconcile,
            divergence,
            tp_cost_fill,
            sell_drain,
            combos_sync,
            horas_extras,
            quarantine_retry,
            sell_in_bono,
            sell_out_drain,
            factura_cargada_alerts,
            producto_specs_preload,
            tienda_nube_sync,
            tienda_nube_orders,
            web_transferencia_recalc,
            whatsapp_reconcile,
            anura_llamadas,
            ventas_fuera_gbp_vivo,
            whatsapp_media_prefetch,
            odoo_sync.sync_usuario,
            odoo_sync.reconcile,
            odoo_cumpleanos,
            mail_sync,
            odoo_clientes.handler,
            mail_idle,
            tn_vinculaciones_handler,
            tn_vinculaciones_push_handler,
            tn_vinculaciones_revision_handler,
            ml_shipments_refresh_open,
            tn_pedidos_sombra_handler,
            tn_pedidos_gbp_handler,
            padron_arca_handler,
            odoo_productos.handler,
            odoo_clientes_carga.handler,
            item_taxes_sync,
            scheduled_jobs_watch,
            odoo_invoices.handler,
            odoo_messages.handler,
            ventas_fuera_envios,
            preparacion_copias.handler,
            mercadopago_informes,
            producto_specs_nuevos,
            odoo_on_choice.handler,
            mercadopago_releases,
            ml_claims_reader,
            ml_notices_watch,
        ]
        assert [h.name for h in registry.REGISTRY] == [
            "order_metrics.drain",
            "order_metrics.reconcile",
            "order_metrics.divergence",
            "tp_cost.fill",
            "sell.drain",
            "combos.sync",
            "rrhh.horas_extras",
            "ml_orders.quarantine_retry",
            "sell_in.bono",
            "sell_out.drain",
            "compras.factura_cargada_alerts",
            "producto_specs.preload",
            "tienda_nube.sync",
            "tienda_nube.orders",
            "web_transf.recalc",
            "whatsapp.reconcile",
            "anura.llamadas",
            "ventas_fuera.gbp_vivo",
            "whatsapp.media_prefetch",
            "odoo_sync_usuario",
            "odoo_reconcile",
            "odoo.cumpleanos",
            "mail.sync",
            "odoo.clientes",
            "mail.idle",
            "tienda_nube.vinculaciones",
            "tienda_nube.vinculaciones_push",
            "tienda_nube.vinculaciones_revision",
            "ml_shipments.refresh_open",
            "tienda_nube.orders_shadow",
            "tienda_nube.orders_gbp",
            "padron.arca",
            "odoo.productos",
            "odoo.clientes_carga",
            "item_taxes.sync",
            "scheduled_jobs.watch",
            "odoo.invoices",
            "odoo.messages",
            "ventas_fuera.envios",
            "preparacion.copias_etiquetas",
            "mercadopago.informes",
            "producto_specs.nuevos",
            "odoo.on_choice",
            "mercadopago.releases",
            "ml_claims.read",
            "ml_notices.watch",
        ]

    def test_no_ml_publications_handler_leaks_into_the_default_registry(self) -> None:
        assert not [h for h in registry.REGISTRY if h.name.startswith("ml_publications.")]


class TestMlPublicationsRegistry:
    def test_contains_the_ml_handlers_in_that_order(self) -> None:
        assert [h.name for h in registry.ML_PUBLICATIONS_REGISTRY] == [
            "ml_publications.refresh",
            "ml_publications.intake",
            "ml_publications.relink",
            "ml_publications.scan",
            "ml_publications.missed_feeds",
            "ml_publications.sweep",
            "ml_publications.verify",
            "ml_publications.promo_refresh",
            "ml_ads.ingest",
            "promo_write.refresh",
            "ml_publications.freshness",
            "ml_billing.sweep",
            "ml_orders.discounts",
            "ml_ads.coupon_campaigns",
            "gestion_full.inbound",
            "gestion_full.reconcile",
            "ml_publications.catalog_competition_refresh",
            "ml_promotions.hay_mejores_boundaries",
            "ml_publications.core_first",
            "promo_price.recompute",
            "stock.snapshot",
            "clasica.auto_delete",
            "publicacion_repair.envio",
            "publicacion_repair.sku",
        ]
        assert registry.ML_PUBLICATIONS_REGISTRY[0] is ml_publications.refresh
        assert registry.ML_PUBLICATIONS_REGISTRY[1] is ml_publications.intake
        assert registry.ML_PUBLICATIONS_REGISTRY[2] is ml_publications.relink
        assert registry.ML_PUBLICATIONS_REGISTRY[3] is ml_publications.scan
        assert registry.ML_PUBLICATIONS_REGISTRY[4] is ml_publications.missed_feeds
        assert registry.ML_PUBLICATIONS_REGISTRY[5] is ml_publications.sweep
        assert registry.ML_PUBLICATIONS_REGISTRY[6] is ml_publications.verify
        assert registry.ML_PUBLICATIONS_REGISTRY[7].name == "ml_publications.promo_refresh"
        assert registry.ML_PUBLICATIONS_REGISTRY[8] is ml_ads.ads
        assert registry.ML_PUBLICATIONS_REGISTRY[9] is promo_write_refresh
        assert registry.ML_PUBLICATIONS_REGISTRY[10] is ml_publications.freshness
        assert registry.ML_PUBLICATIONS_REGISTRY[11] is ml_billing.billing
        assert registry.ML_PUBLICATIONS_REGISTRY[12] is ml_order_discounts.discounts
        assert registry.ML_PUBLICATIONS_REGISTRY[13] is ml_coupon_campaigns.coupon_campaigns
        assert registry.ML_PUBLICATIONS_REGISTRY[14].name == "gestion_full.inbound"
        assert registry.ML_PUBLICATIONS_REGISTRY[15].name == "gestion_full.reconcile"
        assert registry.ML_PUBLICATIONS_REGISTRY[16].name == "ml_publications.catalog_competition_refresh"
        assert registry.ML_PUBLICATIONS_REGISTRY[17] is ml_hay_mejores.boundaries
        assert registry.ML_PUBLICATIONS_REGISTRY[18] is ml_publications.core_first
        assert registry.ML_PUBLICATIONS_REGISTRY[19] is promo_price_recompute
        assert registry.ML_PUBLICATIONS_REGISTRY[20] is stock_snapshot
        assert registry.ML_PUBLICATIONS_REGISTRY[21] is clasica_auto_delete
        assert registry.ML_PUBLICATIONS_REGISTRY[22] is envio_repair
        assert registry.ML_PUBLICATIONS_REGISTRY[23] is sku_repair

    def test_core_first_runs_in_its_own_thread_five_seconds_apart_on_the_refresh_pacer(self) -> None:
        handler = registry.ML_PUBLICATIONS_REGISTRY[18]
        assert handler.own_thread is True
        assert handler.interval == timedelta(seconds=5)
        assert handler.run_at_local is None
        assert handler.channels == ()
        assert handler.pacer is ml_publications.refresh.pacer

    def test_gestion_full_reconcile_runs_in_its_own_thread_every_three_hours_on_the_refresh_pacer(self) -> None:
        handler = registry.ML_PUBLICATIONS_REGISTRY[15]
        assert handler.own_thread is True
        assert handler.interval == timedelta(hours=3)
        assert handler.run_at_local is None
        assert handler.channels == ()
        assert handler.pacer is ml_publications.refresh.pacer

    def test_order_discounts_runs_in_its_own_thread_five_seconds_apart_and_is_not_notify_driven(self) -> None:
        handler = registry.ML_PUBLICATIONS_REGISTRY[12]
        assert handler.own_thread is True
        assert handler.interval == timedelta(seconds=5)
        assert handler.run_at_local is None
        assert handler.channels == ()

    def test_intake_runs_every_fifteen_seconds_and_is_not_notify_driven(self) -> None:
        handler = registry.ML_PUBLICATIONS_REGISTRY[1]
        assert handler.interval == timedelta(seconds=15)
        assert handler.run_at_local is None
        assert handler.channels == ()

    def test_refresh_runs_every_five_seconds_and_is_not_notify_driven(self) -> None:
        handler = registry.ML_PUBLICATIONS_REGISTRY[0]
        assert handler.interval == timedelta(seconds=5)
        assert handler.run_at_local is None
        assert handler.channels == ()

    def test_hay_mejores_boundaries_runs_in_its_own_thread_every_five_minutes_and_is_not_notify_driven(self) -> None:
        handler = registry.ML_PUBLICATIONS_REGISTRY[17]
        assert handler.own_thread is True
        assert handler.interval == timedelta(minutes=5)
        assert handler.run_at_local is None
        assert handler.channels == ()

    def test_verify_runs_daily_at_five_with_a_two_minute_catch_up_and_is_not_notify_driven(self) -> None:
        handler = registry.ML_PUBLICATIONS_REGISTRY[6]
        assert handler.run_at_local == time(5, 0) and handler.interval is None
        assert handler.catch_up_interval == timedelta(minutes=2)
        assert handler.channels == ()


class TestProcessIsolation:
    """The sales worker must not load the ML module: an import failure there would take down
    `pricing-worker` too, against the point of running ML in its own process (design D1)."""

    @staticmethod
    def _run(code: str) -> str:
        import subprocess
        import sys

        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def test_importing_the_runtime_does_not_import_the_ml_handlers(self) -> None:
        code = (
            "import sys, app.workers.runtime, app.workers.registry; "
            "print('app.workers.handlers.ml_publications' in sys.modules, "
            "any(m.startswith('app.services.ml_publications') for m in sys.modules))"
        )
        assert self._run(code) == "False False"

    def test_the_ml_registry_loads_on_first_use_and_is_stable(self) -> None:
        code = (
            "import app.workers.registry as r; a = r.ML_PUBLICATIONS_REGISTRY; "
            "print([h.name for h in a], a is r.ML_PUBLICATIONS_REGISTRY)"
        )
        assert self._run(code) == (
            "['ml_publications.refresh', 'ml_publications.intake', 'ml_publications.relink', "
            "'ml_publications.scan', 'ml_publications.missed_feeds', 'ml_publications.sweep', "
            "'ml_publications.verify', 'ml_publications.promo_refresh', 'ml_ads.ingest', 'promo_write.refresh', "
            "'ml_publications.freshness', 'ml_billing.sweep', 'ml_orders.discounts', 'ml_ads.coupon_campaigns', "
            "'gestion_full.inbound', "
            "'gestion_full.reconcile', 'ml_publications.catalog_competition_refresh', "
            "'ml_promotions.hay_mejores_boundaries', 'ml_publications.core_first', 'promo_price.recompute', "
            "'stock.snapshot', 'clasica.auto_delete', 'publicacion_repair.envio', 'publicacion_repair.sku'] True"
        )
