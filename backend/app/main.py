from contextlib import asynccontextmanager
from fastapi import FastAPI
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.middleware.cors import CORSMiddleware
from datetime import UTC, datetime
import asyncio
import gc
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from app.api.endpoints import (
    sync,
    productos,
    pricing,
    clasica_auto_delete,
    admin,
    auth,
    usuarios,
    auditoria,
    sync_ml,
    marcas_pm,
    mla_banlist,
    producto_banlist,
    ventas_ml,
    ventas_fuera_ml,
    commercial_transactions,
    comisiones,
    calculos,
    configuracion,
    items_sin_mla,
    dashboard_ml,
    dashboard_tplink,
    erp_sync,
    ml_catalog,
    tienda_nube,
    tienda_nube_reconcile,
    tn_pedidos_gbp,
    tn_vinculaciones,
    tn_measurement_profiles,
    gbp_parser,
    ml_publicar_abm,
    notificaciones,
    notificacion_suscripciones,
    offsets_ganancia,
    rentabilidad,
    rentabilidad_fuera,
    vendedores_excluidos,
    ventas_tienda_nube,
    rentabilidad_tienda_nube,
    permisos,
    markups_tienda,
    roles,
    pedidos_preparacion,
    clientes,
    clientes_alta,
    pedidos_export,
    usuarios_erp,
    pedidos_export_v2,
    pedidos_export_simple,
    produccion_banlist,
    turbo_routing,
    pedidos_export_local,
    sale_order_status,
    asignaciones,
    cuentas_corrientes,
    equipos,
    codigos_postales,
    logisticas,
    logisticas_zonas,
    cancelled_in_transit,
    etiquetas_envio,
    config_operaciones,
    preparacion_etiquetas_ml,
    sounds,
    transportes,
    etiquetas_colecta,
    colectas,
    etiquetas_zpl_tools,
)
from app.routers import (
    gestion_full,
    extension,
    api_docs,
    ventas_fuera_pdf,
    document_messages,
    sale_units,
    serial_units,
    ventas_fuera_pedidos,
    shipping_prices,
    consultas,
    ml_bot,
    administracion_bancos,
    administracion_caja,
    administracion_cheques,
    administracion_compras,
    supplier_order_attachments,
    supplier_order_reception,
    supplier_order_money,
    supplier_orders,
    administracion_impuestos,
    administracion_padron_arca,
    administracion_proveedores,
    alertas,
    claims_dashboard,
    document_templates,
    empresas,
    free_shipping_alerts,
    ml_order_metrics,
    ml_promotions,
    ml_ventas_ops,
    ml_metricas,
    ml_publications_admin,
    ml_publications_repair,
    ml_item_status,
    productos_propios,
    costo_si_override,
    cliente_contacto,
    anura_llamadas,
    crm_oportunidades,
    crm_actividad,
    mail_buzones,
    gbp_ws_vendedores,
    mail_bandeja,
    mail_acciones,
    mail_envio,
    mail_dominios,
    mail_firmas,
    mail_sugerencias,
    mail_templates,
    mail_text_values,
    whatsapp_vinculos,
    whatsapp_bandeja,
    whatsapp_customer_history,
    whatsapp_carpetas,
    whatsapp_quick_replies,
    text_variables,
    odoo_tareas,
    odoo_calendario,
    whatsapp_lineas,
    whatsapp_vinculacion,
    whatsapp_webhook,
    mercadopago,
    nubimetrics,
    producto_specs,
    producto_imagenes,
    catalogo_equipos,
    producto_categorias,
    producto_marcas,
    producto_tn_vinculos,
    ml_item_overrides,
    ml_publications_links,
    sell_in_bonos,
    sell_in_compras,
    costo_si,
    sell_out_campanas,
    tacticals,
    ml_ads,
    ml_publications_view,
    ml_publications_envio,
    ml_publications_presets,
    menu_personal,
    ml_publication_color,
    prearmado,
    prearmado_stats,
    pxq,
    mcp_admin_acciones,
    tiendas_oficiales,
    marcas_visibles,
    rrhh_empleados,
    rrhh_unificacion,
    rrhh_fichaje_mobile,
    rrhh_presentismo,
    rrhh_sanciones,
    rrhh_vacaciones,
    rrhh_cuenta_corriente,
    rrhh_horarios,
    rrhh_horas_extras,
    rrhh_cumpleanos,
    rrhh_reportes,
    seriales,
    sse,
    rma_seguimiento,
    rma_control_deposito,
    rma_proveedores,
    weather,
)
from app.tickets.api.endpoints import (
    tickets as tickets_ep,
    sectores as sectores_ep,
    workflows as workflows_ep,
    propuestas as propuestas_ep,
)
from app.core.config import settings, DEV_LIKE_ENVIRONMENTS
from app.core.exceptions import combos_no_sincronizados_handler, http_exception_handler, own_key_refused_handler
from app.services.combos.componentes import CombosNoSincronizados
from app.services.odoo.own_key import Refused as OwnKeyRefused
from app.core.logging import get_logger
from app.core.rate_limit import limiter, rate_limit_exceeded_handler
from app.core.shutdown import noting_stop_signal
from app.mcp import loopback as mcp_loopback
from app.mcp import oauth as mcp_oauth
from app.mcp.runtime import McpRuntime

# Importar `app.events.rrhh_he_hooks` dispara los `@event.listens_for` que
# detectan modificaciones de fichadas / cambios de turno y generan alertas
# o recálculos de Horas Extras. DEBE ocurrir ANTES de `include_router(...)`
# para que los listeners estén activos cuando empiece a aceptar requests.
from app.events import rrhh_he_hooks  # noqa: F401  (side-effect: registra listeners)

logger = get_logger(__name__)

# ── Worker-level lock for background tasks ───────────────────────
# With multiple uvicorn workers, lifespan() runs on EACH worker.
# Without a lock, background tasks run N times (once per worker),
# causing duplicated DB writes, TRUNCATE races, and wasted resources.
# Only one worker acquires the lock; the rest skip background tasks.

_BG_LOCK_PATH = "/tmp/pricing-bg-tasks.lock"
GC_THRESHOLDS = (10_000, 20, 20)  # see lifespan(): the startup heap is frozen, then collected less often


def _try_acquire_bg_lock():
    """Try to acquire exclusive lock for background tasks. Returns fd or None."""
    import fcntl
    import os

    try:
        lock_fd = open(_BG_LOCK_PATH, "w")
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock_fd.write(str(os.getpid()))
        lock_fd.flush()
        return lock_fd  # Keep fd open — lock releases when process exits
    except OSError:
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup/shutdown lifecycle manager."""
    from redis.asyncio import Redis as AsyncRedis

    from app.core.sse import SSEConnectionManager, set_redis

    logger.info("Pricing API started (version=%s, env=%s)", app.version, settings.ENVIRONMENT)
    logger.info("CORS allowed origins: %s", settings.cors_origins)

    # ── Login rate-limit storage reachability probe (best-effort) ──
    # Fail-open by design (see openspec/changes/security-quick-wins/design.md,
    # ADR-5): if this storage is unreachable, login rate limiting is silently
    # disabled. This check never blocks startup — it only gives ops a signal
    # that brute-force protection is armed or not. Bounded by the same
    # 250ms socket timeouts the limiter itself uses (FIX 1).
    # NOTE: `check()` returns bool, it does NOT raise on failure (see
    # limits.storage.redis.RedisStorage.check — it swallows the connection
    # error internally and returns False). The try/except below only guards
    # against a future `limits` version that behaves differently.
    try:
        storage_reachable = limiter._storage.check()
    except Exception:
        storage_reachable = False

    if storage_reachable:
        logger.info("✅ Login rate-limit storage reachable — brute-force protection is armed")
    else:
        logger.warning("⚠️ Rate-limit storage unreachable at startup — login brute-force protection is FAIL-OPEN")

    # ── Redis for SSE pub/sub (best-effort — app works without it) ─
    redis = None
    sse_manager = None
    try:
        redis = AsyncRedis.from_url(settings.REDIS_URL, decode_responses=False)
        await redis.ping()
        set_redis(redis, loop=asyncio.get_running_loop())
        app.state.redis = redis

        sse_manager = SSEConnectionManager(redis, max_connections=settings.SSE_MAX_CONNECTIONS)
        await sse_manager.start()
        app.state.sse_manager = sse_manager
        app.state.sse_heartbeat_seconds = settings.SSE_HEARTBEAT_SECONDS
        logger.info("SSE enabled (Redis connected)")
    except Exception:
        logger.warning("Redis unavailable — SSE disabled, polling fallback active")
        app.state.redis = None
        app.state.sse_manager = None
        app.state.sse_heartbeat_seconds = 30

    # ── Background tasks (only on ONE worker) ─────────────────────
    # BACKGROUND_TASKS_ENABLED=false: this instance starts none (the lock is not even taken). For API copies that
    # share a database with production, where the per-host lock cannot prevent duplicated loops.
    bg_lock_fd = None
    bg_tasks = []

    if not settings.BACKGROUND_TASKS_ENABLED:
        logger.warning("BACKGROUND_TASKS_ENABLED=false: background tasks are disabled on this instance")
    else:
        bg_lock_fd = _try_acquire_bg_lock()

    if bg_lock_fd:
        import os

        logger.info("This worker (pid=%d) owns background tasks", os.getpid())
        bg_tasks = [
            asyncio.create_task(sync_pedidos_preparacion_task()),
            asyncio.create_task(free_shipping_auto_fix_task()),
            asyncio.create_task(sync_sale_orders_task()),
            asyncio.create_task(ml_questions_ingest_task()),
            asyncio.create_task(ml_questions_draft_task()),
            asyncio.create_task(ml_questions_publish_task()),
            asyncio.create_task(ml_messages_ingest_task()),
            asyncio.create_task(ml_messages_draft_task()),
            # Always scheduled — the flag is re-checked on every 300s tick
            # INSIDE `run_vikunja_reconcile_cycle` (review finding: gating
            # task creation on the flag here only reads it at process
            # startup, so flipping the flag on without a restart would
            # leave the loop silently absent even though the hooks — which
            # check the flag live on every request — are already active).
            asyncio.create_task(vikunja_reconcile_task()),
            asyncio.create_task(oc_match_reclaim_task()),
            asyncio.create_task(odoo_avisos_task()),
        ]
    elif settings.BACKGROUND_TASKS_ENABLED:
        import os

        logger.info("This worker (pid=%d) skips background tasks (another worker owns them)", os.getpid())

    # Everything alive by now (modules, models, schemas: ~1 M objects) lives as long as the worker: frozen out of
    # the garbage collector, a full collection walks only what requests allocate. With so few long-lived objects
    # left, the default thresholds ran three full collections per Auditoría de stock request (~390 ms of ~2 s,
    # pubml-lentitud); these run one every few requests (~60 ms each), at the same memory on the local copy.
    # Process-wide (every endpoint, every worker): `GC_TUNING_ENABLED=false` keeps Python's defaults.
    if settings.GC_TUNING_ENABLED:
        gc.freeze()
        gc.set_threshold(*GC_THRESHOLDS)

    # MCP server (/api/mcp): no-op while MCP_PUBLIC_BASE_URL is unset.
    with noting_stop_signal():
        async with mcp_runtime.run():
            yield

    # Shutdown
    logger.info("Pricing API shutting down")
    for task in bg_tasks:
        task.cancel()
    for task in bg_tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass

    if sse_manager:
        await sse_manager.stop()
    if redis:
        await redis.close()
    if bg_lock_fd:
        import fcntl

        fcntl.flock(bg_lock_fd, fcntl.LOCK_UN)
        bg_lock_fd.close()


def _docs_urls(environment: str) -> dict[str, str | None]:
    """Return docs/redoc/openapi URL kwargs, disabled outside dev-like envs.

    Passing None to FastAPI disables the corresponding route entirely. One flag
    gates all three because Swagger UI and ReDoc both fetch openapi_url.
    Enabled for `DEV_LIKE_ENVIRONMENTS` ("development", "testing") — CI runs
    with ENVIRONMENT=testing and still needs the docs affordances reachable.
    """
    if environment in DEV_LIKE_ENVIRONMENTS:
        return {
            "docs_url": "/api/docs",
            "redoc_url": "/api/redoc",
            "openapi_url": "/api/openapi.json",
        }
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


app = FastAPI(
    title="Pricing API",
    description="API para gestión de precios de productos",
    version="1.0.0",
    lifespan=lifespan,
    **_docs_urls(settings.ENVIRONMENT),
)

# Global error handler — ensures all errors follow the standard envelope.
# Registered on Starlette's base HTTPException (not just FastAPI's subclass) so
# genuinely-unmatched routes (raised by Starlette's own routing, which uses the
# base class) are normalized identically to explicit `HTTPException` raises in
# handlers — so a bare 404 raised by an env-gated route (see `require_dev_or_test`)
# stays byte-indistinguishable from a nonexistent route.
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(CombosNoSincronizados, combos_no_sincronizados_handler)
app.add_exception_handler(OwnKeyRefused, own_key_refused_handler)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-Etiquetas-Detectadas",
        "X-LH-Modificados",
        "X-LH-Heterogeneo",
        "X-LL-Warning",
        "Content-Disposition",
    ],
)

# Incluir routers
app.include_router(auth.router, prefix="/api", tags=["Autenticación"])
# MCP server for AI clients: OAuth endpoints (incl. the root /.well-known metadata) and /api/mcp itself.
app.include_router(mcp_oauth.router, tags=["MCP"])
mcp_runtime = McpRuntime(lambda: app)
mcp_loopback.bind_app(lambda: app)
app.add_route("/api/mcp", mcp_runtime, include_in_schema=False)
app.include_router(sync.router, prefix="/api", tags=["Sincronización"])
app.include_router(productos.router, prefix="/api", tags=["Productos"])
app.include_router(pricing.router, prefix="/api", tags=["Pricing"])
app.include_router(clasica_auto_delete.router, prefix="/api", tags=["Pricing"])
app.include_router(admin.router, prefix="/api", tags=["Admin"])
app.include_router(api_docs.router, prefix="/api", tags=["API docs"])
app.include_router(ventas_fuera_pdf.router, prefix="/api")
app.include_router(ventas_fuera_pedidos.router, prefix="/api")
app.include_router(serial_units.router, prefix="/api")
app.include_router(sale_units.router, prefix="/api")
app.include_router(shipping_prices.router, prefix="/api")
app.include_router(document_messages.router, prefix="/api")
app.include_router(extension.router, prefix="/api")
app.include_router(usuarios.router, prefix="/api", tags=["usuarios"])
app.include_router(auditoria.router, prefix="/api", tags=["auditoria"])
app.include_router(sync_ml.router, prefix="/api", tags=["sync-ml"])
app.include_router(marcas_pm.router, prefix="/api", tags=["marcas-pm"])
app.include_router(mla_banlist.router, prefix="/api", tags=["mla-banlist"])
app.include_router(producto_banlist.router, prefix="/api", tags=["producto-banlist"])
app.include_router(ventas_ml.router, prefix="/api", tags=["ventas-ml"])
app.include_router(ml_order_metrics.router, prefix="/api", tags=["ML Order Metrics"])
app.include_router(ventas_fuera_ml.router, prefix="/api", tags=["ventas-fuera-ml"])
app.include_router(commercial_transactions.router, prefix="/api", tags=["commercial-transactions"])
app.include_router(comisiones.router, prefix="/api", tags=["comisiones"])
app.include_router(calculos.router, prefix="/api", tags=["calculos"])
app.include_router(configuracion.router, prefix="/api", tags=["configuracion"])
app.include_router(items_sin_mla.router, prefix="/api/items-sin-mla", tags=["items-sin-mla"])
app.include_router(dashboard_ml.router, prefix="/api", tags=["dashboard-ml"])
app.include_router(dashboard_tplink.router, prefix="/api", tags=["dashboard-tplink"])
app.include_router(erp_sync.router, prefix="/api", tags=["erp-sync"])
app.include_router(ml_catalog.router, prefix="/api/ml-catalog", tags=["ml-catalog"])
app.include_router(tienda_nube.router, prefix="/api/tienda-nube", tags=["tienda-nube"])
app.include_router(tienda_nube_reconcile.router, prefix="/api", tags=["tienda-nube-reconcile"])
app.include_router(tn_vinculaciones.router, prefix="/api")
app.include_router(tn_pedidos_gbp.router, prefix="/api")
app.include_router(tn_measurement_profiles.router, prefix="/api", tags=["tn-measurement-profiles"])
app.include_router(gbp_parser.router, prefix="/api", tags=["gbp-parser"])
app.include_router(ml_publicar_abm.router, prefix="/api", tags=["ML-Publicar integrations"])
app.include_router(notificacion_suscripciones.router, prefix="/api", tags=["notificaciones"])
app.include_router(notificaciones.router, prefix="/api", tags=["notificaciones"])
app.include_router(offsets_ganancia.router, prefix="/api", tags=["offsets-ganancia"])
app.include_router(rentabilidad.router, prefix="/api", tags=["rentabilidad"])
app.include_router(rentabilidad_fuera.router, prefix="/api", tags=["rentabilidad-fuera"])
app.include_router(vendedores_excluidos.router, prefix="/api", tags=["vendedores-excluidos"])
app.include_router(ventas_tienda_nube.router, prefix="/api", tags=["ventas-tienda-nube"])
app.include_router(rentabilidad_tienda_nube.router, prefix="/api", tags=["rentabilidad-tienda-nube"])
app.include_router(permisos.router, prefix="/api", tags=["permisos"])
app.include_router(markups_tienda.router, prefix="/api", tags=["markups-tienda"])
app.include_router(roles.router, prefix="/api", tags=["roles"])
app.include_router(pedidos_preparacion.router, prefix="/api", tags=["pedidos-preparacion"])
# Before `clientes`: its `/clientes/{cust_id}` routes must never see `/clientes/alta/...` (cargador-clientes PR3).
app.include_router(clientes_alta.router, prefix="/api")
app.include_router(clientes.router, prefix="/api", tags=["clientes"])
app.include_router(pedidos_export.router, prefix="/api", tags=["pedidos-export"])
app.include_router(pedidos_export_v2.router, prefix="/api", tags=["pedidos-export-v2"])
app.include_router(pedidos_export_simple.router, prefix="/api", tags=["pedidos-export-simple"])
app.include_router(pedidos_export_local.router, prefix="/api", tags=["pedidos-export-local"])
app.include_router(sale_order_status.router, prefix="/api", tags=["sale-order-status"])
app.include_router(usuarios_erp.router, prefix="/api", tags=["usuarios-erp"])
app.include_router(produccion_banlist.router, prefix="/api", tags=["produccion-banlist"])
app.include_router(prearmado.router, prefix="/api", tags=["prearmado"])
app.include_router(prearmado_stats.router, prefix="/api", tags=["prearmados-stats"])
app.include_router(turbo_routing.router, prefix="/api", tags=["turbo-routing"])
app.include_router(alertas.router, prefix="/api", tags=["alertas"])
app.include_router(asignaciones.router, prefix="/api/asignaciones", tags=["asignaciones"])
app.include_router(cuentas_corrientes.router, prefix="/api", tags=["cuentas-corrientes"])
app.include_router(equipos.router, prefix="/api", tags=["equipos"])
app.include_router(codigos_postales.router, prefix="/api", tags=["codigos-postales"])
app.include_router(logisticas.router, prefix="/api", tags=["logisticas"])
app.include_router(logisticas_zonas.router, prefix="/api", tags=["logisticas"])
app.include_router(cancelled_in_transit.router, prefix="/api", tags=["cancelled-in-transit"])
app.include_router(etiquetas_envio.router, prefix="/api", tags=["etiquetas-envio"])
app.include_router(config_operaciones.router, prefix="/api", tags=["config-operaciones"])
app.include_router(preparacion_etiquetas_ml.router, prefix="/api", tags=["preparacion-etiquetas-ml"])
app.include_router(sounds.router, prefix="/api", tags=["sounds"])
app.include_router(transportes.router, prefix="/api", tags=["transportes"])
app.include_router(seriales.router, prefix="/api", tags=["seriales"])
app.include_router(rma_seguimiento.router, prefix="/api", tags=["rma-seguimiento"])
app.include_router(rma_control_deposito.router, prefix="/api", tags=["rma-control-deposito"])
app.include_router(rma_proveedores.router, prefix="/api", tags=["RMA Proveedores"])
app.include_router(claims_dashboard.router, prefix="/api", tags=["Claims Dashboard"])
app.include_router(etiquetas_colecta.router, prefix="/api", tags=["etiquetas-colecta"])
app.include_router(colectas.router, prefix="/api", tags=["colectas"])
app.include_router(etiquetas_zpl_tools.router, prefix="/api", tags=["etiquetas-zpl-tools"])
app.include_router(weather.router, prefix="/api", tags=["weather"])
app.include_router(free_shipping_alerts.router, prefix="/api", tags=["free-shipping-alerts"])
app.include_router(ml_promotions.router, prefix="/api")
app.include_router(ml_ventas_ops.router, prefix="/api")
app.include_router(ml_metricas.router, prefix="/api")
app.include_router(ml_publications_admin.router, prefix="/api")
app.include_router(ml_publications_repair.router, prefix="/api")
app.include_router(ml_publications_links.router, prefix="/api")
app.include_router(ml_item_status.router, prefix="/api")
app.include_router(productos_propios.router, prefix="/api")
app.include_router(costo_si_override.router, prefix="/api")
app.include_router(cliente_contacto.router, prefix="/api")
app.include_router(anura_llamadas.router, prefix="/api")
app.include_router(crm_oportunidades.router, prefix="/api")
app.include_router(crm_actividad.router, prefix="/api")
app.include_router(mail_buzones.router, prefix="/api")
app.include_router(gbp_ws_vendedores.router, prefix="/api")
app.include_router(mail_bandeja.router, prefix="/api")
app.include_router(mail_envio.router, prefix="/api")
app.include_router(mail_firmas.router, prefix="/api")
app.include_router(mail_sugerencias.router, prefix="/api")
app.include_router(mail_templates.router, prefix="/api")
app.include_router(mail_text_values.router, prefix="/api")
app.include_router(mail_dominios.router, prefix="/api")
app.include_router(mail_acciones.router, prefix="/api")
app.include_router(whatsapp_vinculos.router, prefix="/api")
app.include_router(whatsapp_bandeja.router, prefix="/api")
app.include_router(whatsapp_customer_history.router, prefix="/api")
app.include_router(whatsapp_carpetas.router, prefix="/api")
app.include_router(whatsapp_quick_replies.router, prefix="/api")
app.include_router(text_variables.router, prefix="/api")
app.include_router(odoo_tareas.router, prefix="/api")
app.include_router(odoo_calendario.router, prefix="/api")
app.include_router(whatsapp_lineas.router, prefix="/api")
app.include_router(whatsapp_vinculacion.router, prefix="/api")
app.include_router(whatsapp_webhook.router, prefix="/api")
app.include_router(nubimetrics.router, prefix="/api")
app.include_router(mercadopago.router, prefix="/api")
app.include_router(producto_specs.router, prefix="/api")
app.include_router(producto_imagenes.router, prefix="/api")
app.include_router(catalogo_equipos.router, prefix="/api")
app.include_router(producto_categorias.router, prefix="/api")
app.include_router(producto_marcas.router, prefix="/api")
app.include_router(producto_tn_vinculos.router, prefix="/api")
app.include_router(ml_item_overrides.router, prefix="/api")
app.include_router(gestion_full.router, prefix="/api")
app.include_router(sell_in_compras.router, prefix="/api")
app.include_router(sell_in_bonos.router, prefix="/api")
app.include_router(costo_si.router, prefix="/api")
app.include_router(sell_out_campanas.router, prefix="/api")
app.include_router(tacticals.router, prefix="/api")
app.include_router(ml_publications_view.router, prefix="/api")
app.include_router(ml_publications_envio.router, prefix="/api")
app.include_router(ml_publications_presets.router, prefix="/api")
app.include_router(menu_personal.router, prefix="/api")
app.include_router(ml_publication_color.router, prefix="/api")
app.include_router(ml_ads.router, prefix="/api")
app.include_router(ml_ads.cupones_router, prefix="/api")
app.include_router(pxq.router, prefix="/api")
app.include_router(mcp_admin_acciones.router, prefix="/api")
app.include_router(tiendas_oficiales.router, prefix="/api")
app.include_router(marcas_visibles.router, prefix="/api")
app.include_router(document_templates.router, prefix="/api", tags=["document-templates"])
app.include_router(rrhh_empleados.router, prefix="/api", tags=["rrhh"])
app.include_router(rrhh_unificacion.router, prefix="/api", tags=["rrhh"])
app.include_router(rrhh_presentismo.router, prefix="/api", tags=["rrhh-presentismo"])
app.include_router(rrhh_sanciones.router, prefix="/api", tags=["rrhh-sanciones"])
app.include_router(rrhh_vacaciones.router, prefix="/api", tags=["rrhh-vacaciones"])
app.include_router(rrhh_cuenta_corriente.router, prefix="/api", tags=["rrhh-cuenta-corriente"])
app.include_router(rrhh_horarios.router, prefix="/api", tags=["rrhh-horarios"])
app.include_router(rrhh_horas_extras.router, prefix="/api", tags=["rrhh-horas-extras"])
app.include_router(rrhh_fichaje_mobile.router, prefix="/api", tags=["rrhh-fichaje-mobile"])
app.include_router(rrhh_cumpleanos.router, prefix="/api", tags=["rrhh-cumpleanos"])
app.include_router(rrhh_reportes.router, prefix="/api", tags=["rrhh-reportes"])
app.include_router(sse.router, prefix="/api", tags=["SSE"])

# ── Módulo Consultas ───────────────────────────────────────────────
app.include_router(consultas.router, prefix="/api")

# ── ML Bot - Preguntas (Slice F) ──────────────────────────────────
app.include_router(ml_bot.router, prefix="/api")

# ── Módulo Administración (sector empresa) ────────────────────────
app.include_router(empresas.router, prefix="/api", tags=["admin-empresas"])
app.include_router(administracion_proveedores.router, prefix="/api", tags=["Administración - Proveedores"])
app.include_router(administracion_bancos.router, prefix="/api", tags=["Administración - Bancos"])
app.include_router(administracion_impuestos.router, prefix="/api", tags=["Administración - Impuestos"])
app.include_router(administracion_padron_arca.router, prefix="/api")
app.include_router(administracion_caja.router, prefix="/api", tags=["Administración - Caja"])
app.include_router(administracion_compras.router, prefix="/api", tags=["Administración - Compras"])
# Before the orders: it has fixed paths among theirs.
app.include_router(supplier_order_reception.router, prefix="/api", tags=["Administración - Compras nuevas"])
app.include_router(supplier_orders.router, prefix="/api", tags=["Administración - Compras nuevas"])
app.include_router(supplier_order_attachments.router, prefix="/api", tags=["Administración - Compras nuevas"])
app.include_router(supplier_order_money.router, prefix="/api", tags=["Administración - Compras nuevas"])
app.include_router(administracion_cheques.router, prefix="/api", tags=["Administración - Cheques"])

# ── Tickets module ────────────────────────────────────────────────
app.include_router(tickets_ep.router, prefix="/api/tickets", tags=["tickets"])
app.include_router(sectores_ep.router, prefix="/api/tickets", tags=["tickets-sectores"])
app.include_router(workflows_ep.router, prefix="/api/tickets", tags=["tickets-workflows"])
app.include_router(propuestas_ep.router, prefix="/api/tickets", tags=["tickets-propuestas"])


@app.get("/")
async def root():
    return {"message": "Pricing API", "version": "1.0.0", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "ok", "timestamp": datetime.now(UTC).isoformat()}


async def sync_pedidos_preparacion_task():
    """
    Tarea de background que sincroniza pedidos en preparación cada 5 minutos.
    """
    from app.scripts.sync_pedidos_preparacion import sync_pedidos_preparacion

    # Esperar 30 segundos después del inicio para que todo esté listo
    await asyncio.sleep(30)
    logger.info("Background task started: sync pedidos preparacion (interval=300s)")

    while True:
        try:
            await sync_pedidos_preparacion()
        except Exception as e:
            logger.error("Sync pedidos preparacion failed: %s", e, exc_info=True)

        # Esperar 5 minutos
        await asyncio.sleep(300)


async def sync_sale_orders_task():
    """
    Tarea de background que sincroniza sale orders del ERP cada 10 minutos.
    Trae headers + details actualizados de los últimos 7 días.
    """
    from app.scripts.sync_sale_orders_all import main_async

    # Esperar 60 segundos para no competir con el startup
    await asyncio.sleep(60)
    logger.info("Background task started: sync sale orders (interval=600s)")

    while True:
        try:
            await main_async(days=7)
        except Exception as e:
            logger.error("Sync sale orders failed: %s", e, exc_info=True)

        # Esperar 10 minutos
        await asyncio.sleep(600)


async def _resolve_ml_bot_poll_interval_seconds() -> int:
    """Judgment Day fix: `poll_interval_seconds` is seeded/documented as the
    panel-editable interval for the ml-bot ingest/draft loops below, but was
    never actually read — both loops hardcoded `asyncio.sleep(30)`. Read live
    from a short-lived DB session (ADR-5) each tick; any failure (DB error,
    malformed value already handled inside `resolve_poll_interval_seconds`)
    falls back to the same default so a bad read can never crash the loop.
    """
    from app.core.database import get_background_db
    from app.services.ml_questions import policy

    try:
        with get_background_db() as db:
            return policy.resolve_poll_interval_seconds(db)
    except Exception as exc:
        logger.warning("ml-bot: failed to resolve poll_interval_seconds, using default=30s: %s", exc)
        return 30


async def ml_questions_ingest_task():
    """
    Tarea de background que ingesta preguntas nuevas de MercadoLibre
    (topic='questions') desde la BD mlwebhook hacia ml_bot_questions
    (Slice C — solo ingesta, sin drafting ni publicación).
    """
    from app.services.ml_questions.ingestion_service import run_ml_questions_ingest_cycle

    # Esperar 60 segundos para que todo esté listo (DB, ML client, etc.)
    await asyncio.sleep(60)
    logger.info("Background task started: ml_questions_ingest (interval=poll_interval_seconds, default 30s)")

    while True:
        try:
            stats = await run_ml_questions_ingest_cycle()
            if stats["ingested"] or stats["duplicates"] or stats["skipped_answered"]:
                logger.info("ML questions ingest stats: %s", stats)
        except Exception as e:
            logger.error("ML questions ingest failed: %s", e, exc_info=True)

        # Intervalo panel-editable (ml_bot_config.poll_interval_seconds), fail-safe default 30s.
        await asyncio.sleep(await _resolve_ml_bot_poll_interval_seconds())


async def ml_questions_publish_task():
    """
    Tarea de background que publica en ML las preguntas cuyo wait_until ya
    venció (Slice E — wait-window publisher): claim CAS, POST /answers fuera
    de cualquier sesión de DB, y ruteo a published/waiting(retry)/failed.
    """
    from app.services.ml_questions.publisher_service import run_ml_questions_publish_cycle

    # Esperar 120 segundos para que ingesta (60s) y drafting (90s) ya hayan
    # corrido al menos una vez y existan filas 'waiting' para publicar.
    await asyncio.sleep(120)
    logger.info("Background task started: ml_questions_publish (interval=poll_interval_seconds, default 30s)")

    while True:
        try:
            stats = await run_ml_questions_publish_cycle()
            if stats["published"] or stats["retry"] or stats["failed"]:
                logger.info("ML questions publish stats: %s", stats)
        except Exception as e:
            logger.error("ML questions publish failed: %s", e, exc_info=True)

        # Intervalo panel-editable (ml_bot_config.poll_interval_seconds), fail-safe default 30s.
        await asyncio.sleep(await _resolve_ml_bot_poll_interval_seconds())


async def odoo_avisos_task():
    """
    Background task (Odoo P8, study §9): every 5 minutes, the `agenda.*` bell notices of each user with
    `odoo.calendario_tareas`, read from Odoo with that user's own key. The run is synchronous (Odoo JSON-RPC and the
    DB), so it goes to a thread. Only the error's class is logged: Odoo's own text never reaches a log line.
    """
    from app.services.odoo.avisos import INTERVALO_SEGUNDOS, correr_avisos

    await asyncio.sleep(90)
    logger.info("Background task started: odoo_avisos (interval=%ds)", INTERVALO_SEGUNDOS)

    while True:
        try:
            await asyncio.to_thread(correr_avisos)
        except Exception as e:
            logger.error("Odoo notices run failed: %s", type(e).__name__)

        await asyncio.sleep(INTERVALO_SEGUNDOS)


async def vikunja_reconcile_task():
    """
    Background task (sdd/tickets-sync-vikunja PR 2): 300s crash backstop for
    the ticket->Vikunja sync pipeline. Always scheduled (single-worker
    `bg_lock_fd` block above); `run_vikunja_reconcile_cycle` itself checks
    `TICKETS_VIKUNJA_SYNC_ENABLED` on every tick and no-ops when it is off,
    so flipping the flag on takes effect without a process restart.
    """
    from app.tickets.services.vikunja_sync_service import run_vikunja_reconcile_cycle

    await asyncio.sleep(60)
    logger.info("Background task started: vikunja_reconcile (interval=300s)")

    while True:
        try:
            stats = await run_vikunja_reconcile_cycle()
            if any(stats.values()):
                logger.info("Vikunja reconcile stats: %s", stats)
        except Exception as e:
            logger.error("Vikunja reconcile cycle failed: %s", e, exc_info=True)

        await asyncio.sleep(300)


async def ml_messages_ingest_task():
    """
    Tarea de background que ingesta mensajes postventa nuevos de
    MercadoLibre (topic='messages') desde la BD mlwebhook hacia
    ml_bot_messages (ml-bot postventa messages MVP, PR1 — solo ingesta,
    read-only, sin drafting ni publicación).
    """
    from app.services.ml_messages.ingestion_service import run_ml_messages_ingest_cycle

    # Esperar 60 segundos para que todo esté listo (DB, ML client, etc.) —
    # mismo warm-up que ml_questions_ingest_task.
    await asyncio.sleep(60)
    logger.info("Background task started: ml_messages_ingest (interval=poll_interval_seconds, default 30s)")

    while True:
        try:
            stats = await run_ml_messages_ingest_cycle()
            if stats["created"] or stats["read_updated"] or stats["duplicates"] or stats["outgoing_skipped"]:
                logger.info("ML messages ingest stats: %s", stats)
        except Exception as e:
            logger.error("ML messages ingest failed: %s", e, exc_info=True)

        # Intervalo panel-editable (ml_bot_config.poll_interval_seconds), fail-safe default 30s.
        await asyncio.sleep(await _resolve_ml_bot_poll_interval_seconds())


async def ml_messages_draft_task():
    """
    Tarea de background que orquesta el drafting + clasificación de mensajes
    postventa (sdd/ml-bot-messages-reply, Phase A/PR1): settle+aggregate por
    pack -> claim CAS -> contexto escopeado (thread-scoped) + LLM -> ruteo a
    awaiting_human/blocked_claim/failed. NUNCA envía a ML (Phase A no tiene
    auto-send; el envío requiere toma de control humana, Phase B/PR2).
    """
    from app.services.ml_messages.drafting_service import run_ml_messages_draft_cycle

    # Esperar 120 segundos para que ingesta de mensajes (60s) ya haya corrido
    # al menos una vez y existan filas para agregar/draftear.
    await asyncio.sleep(120)
    logger.info("Background task started: ml_messages_draft (interval=poll_interval_seconds, default 30s)")

    while True:
        try:
            stats = await run_ml_messages_draft_cycle()
            if any(stats.values()):
                logger.info("ML messages draft stats: %s", stats)
        except Exception as e:
            logger.error("ML messages draft failed: %s", e, exc_info=True)

        # Intervalo panel-editable (ml_bot_config.poll_interval_seconds), fail-safe default 30s.
        await asyncio.sleep(await _resolve_ml_bot_poll_interval_seconds())


async def ml_questions_draft_task():
    """
    Tarea de background que orquesta el drafting de preguntas nuevas
    (status='received') vía el pipeline LLM (Slice D2): claim CAS,
    manipulation-signal check, contexto escopeado + Groq, denylist,
    y ruteo a waiting/pending_morning/failed.
    """
    from app.services.ml_questions.drafting_service import run_ml_questions_draft_cycle

    # Esperar 90 segundos para que ingesta (60s) ya haya corrido al menos una vez.
    await asyncio.sleep(90)
    logger.info("Background task started: ml_questions_draft (interval=poll_interval_seconds, default 30s)")

    while True:
        try:
            stats = await run_ml_questions_draft_cycle()
            if not stats.get("not_eligible"):
                logger.info("ML questions draft stats: %s", stats)
        except Exception as e:
            logger.error("ML questions draft failed: %s", e, exc_info=True)

        # Intervalo panel-editable (ml_bot_config.poll_interval_seconds), fail-safe default 30s.
        await asyncio.sleep(await _resolve_ml_bot_poll_interval_seconds())


async def free_shipping_auto_fix_task():
    """
    Tarea de background que desactiva envío gratis en publicaciones
    con free_shipping_error=true (no mandatory) cada 5 minutos.
    """
    from app.services.free_shipping_auto_fix import run_free_shipping_auto_fix

    # Esperar 60 segundos para que todo esté listo (DB, ML client, etc.)
    await asyncio.sleep(60)
    logger.info("Background task started: free_shipping_auto_fix (interval=300s)")

    while True:
        try:
            stats = await run_free_shipping_auto_fix()
            if stats["fixed"] > 0 or stats["failed"] > 0:
                logger.info("Free shipping auto-fix stats: %s", stats)
        except Exception as e:
            logger.error("Free shipping auto-fix failed: %s", e, exc_info=True)

        # Esperar 5 minutos
        await asyncio.sleep(300)


async def oc_match_reclaim_task():
    """
    Mark OC-match jobs stuck in ``running`` > 45 min as retryable ``error``.

    Upload still enqueues + runs the worker immediately via BackgroundTasks.
    This sweep only cleans zombies after crash/restart when nobody opens the
    OC Match tab (list/detail/retry also reclaim on demand). Interval: 10 min.
    """
    from app.core.database import get_background_db
    from app.services.oc_match.enqueue import reclaim_stale_running

    await asyncio.sleep(45)
    logger.info("Background task started: oc-match reclaim stale running (interval=600s)")

    while True:
        try:
            with get_background_db() as db:
                marked = reclaim_stale_running(db)
            if marked:
                logger.info("oc-match reclaim marked %s stale running job(s)", marked)
        except Exception as e:
            logger.error("oc-match reclaim failed: %s", e, exc_info=True)
        await asyncio.sleep(600)
